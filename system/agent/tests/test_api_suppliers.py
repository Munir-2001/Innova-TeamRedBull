"""Supplier analysis (`GET /ui/suppliers`), on the synthetic package only.

Checked against an independent count over `po_lines`: only what is known at as_of (lines ordered
by then, receipts by then), on time = received within 7 days of `d_original`, no final-value
date read (moving `d_due` changes nothing), the score only with enough received lines, scoping.
"""

import shutil
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.api.suppliers import MIN_RECEIVED, reason
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from tests.conftest import TEST_TOKEN, _clear_caches

ANCHOR = date(2025, 6, 16)
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("suppliers")
    write_contract(ChainConfig(), out)
    return out


def _client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(package_dir, monkeypatch)
    events_api.clear_caches()


def _get(client: TestClient, as_of: date, **params: Any) -> Any:
    response = client.get(
        "/ui/suppliers", headers=HEADERS, params={"as_of": as_of.isoformat(), **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _expected(package_dir: Path, as_of: date) -> dict[str, tuple[int, int, int, int]]:
    """(lines, open, received, on time) per supplier, counted here without the app's code."""
    with duckdb.connect() as con:
        rows = con.execute(
            """SELECT upper(trim(supplier)), count(*),
                      count(*) FILTER (d_received IS NULL OR d_received > ?),
                      count(*) FILTER (d_received <= ?),
                      count(*) FILTER (d_received <= ? AND d_received <= d_original + 7)
               FROM read_parquet(?) WHERE d_order <= ? AND supplier IS NOT NULL GROUP BY 1""",
            [as_of, as_of, as_of, str(package_dir / "contract" / "po_lines.parquet"), as_of],
        ).fetchall()
    return {str(s): (int(a), int(b), int(c), int(d)) for s, a, b, c, d in rows}


@pytest.mark.parametrize(
    "as_of", [ANCHOR - timedelta(days=60), ANCHOR, ANCHOR + timedelta(days=60)]
)
def test_counts_are_what_was_known_at_as_of(
    client: TestClient, package_dir: Path, as_of: date
) -> None:
    body = _get(client, as_of, limit=1000)
    expected = _expected(package_dir, as_of)
    assert body["total"] == len(expected) and len(body["items"]) == len(expected)
    for row in body["items"]:
        lines, open_, received, on_time = expected[row["supplier"]]
        assert (row["lines"], row["open_lines"], row["received"]) == (lines, open_, received)
        share = on_time / received if received else None
        if share is None:
            assert row["on_time_share"] is None
        else:
            assert row["on_time_share"] == pytest.approx(share)
        assert row["score"] == (
            round(share * 100) if share is not None and received >= MIN_RECEIVED else None
        )
        assert len(row["items"]) <= 3
        assert row["reason"]["en"] and row["reason"]["it"]
    opens = [r["open_lines"] for r in body["items"]]
    assert opens == sorted(opens, reverse=True)  # most open lines first


def test_final_value_dates_change_nothing(
    package_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    before = _get(client, ANCHOR, limit=1000)
    copy = tmp_path / "pkg"
    shutil.copytree(package_dir, copy)
    path = copy / "contract" / "po_lines.parquet"
    with duckdb.connect() as con:
        con.execute(
            "COPY (SELECT * REPLACE (d_due + 40 AS d_due) FROM read_parquet(?)) "
            "TO ? (FORMAT parquet)",
            [str(path), str(tmp_path / "moved.parquet")],
        )
    shutil.move(tmp_path / "moved.parquet", path)
    moved = _client(copy, monkeypatch)
    try:
        after = _get(moved, ANCHOR, limit=1000)
    finally:
        events_api.clear_caches()
    assert after == before


def test_limit_and_auth(client: TestClient) -> None:
    body = _get(client, ANCHOR, limit=2)
    assert len(body["items"]) == 2 and body["total"] >= 2
    assert client.get("/ui/suppliers", params={"as_of": ANCHOR.isoformat()}).status_code == 401
    after = client.get("/ui/suppliers", headers=HEADERS, params={"as_of": "2099-01-01"})
    assert after.status_code == 422


def test_reason_is_built_from_the_numbers() -> None:
    row = {"received": 10, "mean_days_late": 2.5, "delay_emails_window": 3, "at_risk": 2}
    text = reason(row, 0.8)
    assert text.en == (
        "On time on 80% of 10 received lines (mean 2.5 days late); "
        "3 delay emails in 90 days, 2 open lines likely late."
    )
    assert "80%" in text.it and "3 email di ritardo" in text.it
    few = reason({**row, "received": 2}, 1.0)
    assert few.en.startswith("Too few received lines") and "(2)" in few.en
