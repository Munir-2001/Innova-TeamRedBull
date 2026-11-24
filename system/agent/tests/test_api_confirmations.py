"""The Confirmations list (`GET /ui/confirmations`) on the synthetic package and the synthetic
confirmations store (`fixtures/confirmations.py`): sections from the stored verdicts, only what
was known at as_of, the machine lock on the store, no store = empty. Counts and kinds only."""

import datetime as dt
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.confirmations import section_of
from innova_agent.api.main import create_app
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.confirmations import CASES, seed_confirmations
from innova_agent.scoping import Scope
from steps.confirmations.read import ConfirmationReading
from steps.s03_po_line.confirmations_store import ConfirmationsStore
from steps.shared.contract import schema as cs
from tests.conftest import TEST_TOKEN, _clear_caches

HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("confirmations")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def store(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("store") / "confirmations.duckdb"
    seed_confirmations(package_dir, path)
    return path


@pytest.fixture(scope="module")
def export_date(package_dir: Path) -> dt.date:
    manifest = json.loads((package_dir / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    return dt.date.fromisoformat(manifest["export_date"])


def _client(package_dir: Path, store: Path | None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("CONFIRMATIONS_STORE", str(store) if store else "")
    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


@pytest.fixture
def client(package_dir: Path, store: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(package_dir, store, monkeypatch)
    events_api.clear_caches()


def _get(client: TestClient, as_of: dt.date, status: int = 200) -> Any:
    response = client.get("/ui/confirmations", headers=HEADERS, params={"as_of": as_of.isoformat()})
    assert response.status_code == status, response.text
    return response.json()


def test_sections_follow_the_stored_verdicts(client: TestClient, export_date: dt.date) -> None:
    body = _get(client, export_date)
    assert body["available"] is True and body["check_version"]
    assert body["counts"] == {"mismatched": 4, "matched": 1, "to_check": 1}
    assert body["not_confirmation"] == 1
    assert len(body["items"]) == len(CASES) - 1
    sections = [i["section"] for i in body["items"]]
    assert sections == sorted(sections, key=["mismatched", "to_check", "matched"].index)
    fields = sorted(f for i in body["items"] for f in i["fields"])
    assert fields == ["date", "item", "price", "quantity"]
    for item in body["items"]:
        if item["section"] == "mismatched":
            assert item["supplier"] and item["po_number"]
            assert {d["field"] for d in item["differences"]} >= set(item["fields"])
            for diff in item["differences"]:
                assert diff["po_value"] != diff["confirmed_value"]
        if item["section"] == "matched":
            assert item["differences"] == [] and item["n_ok"] > 0
        if item["section"] == "to_check":
            assert item["reason"] == "po_ref_unclear" and item["verdict"] is None


def test_only_emails_known_at_as_of(client: TestClient, store: Path) -> None:
    with ConfirmationsStore.read_only(store) as s:
        sent = sorted({d for _, d, _ in s.readings_until(dt.date(2100, 1, 1))})
    first = _get(client, sent[0])
    known = sum(first["counts"].values()) + first["not_confirmation"]
    assert 1 <= known < len(CASES)
    before = _get(client, sent[0] - dt.timedelta(days=1))
    assert before["items"] == [] and before["not_confirmation"] == 0


def test_no_store_is_an_empty_list(
    package_dir: Path, export_date: dt.date, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _get(_client(package_dir, None, monkeypatch), export_date)
    assert body["available"] is False and body["items"] == []
    assert body["counts"] == {"mismatched": 0, "matched": 0, "to_check": 0}


def test_a_store_with_real_rows_is_locked_on_a_laptop(
    package_dir: Path,
    export_date: dt.date,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = tmp_path / "confirmations.duckdb"
    with ConfirmationsStore(real) as s:
        reading = ConfirmationReading(status="invalid_json", model="m", n_pdfs=1)
        s.insert_reading("e-1", export_date, reading, source="import", synthetic=False)
    response = _client(package_dir, real, monkeypatch).get(
        "/ui/confirmations", headers=HEADERS, params={"as_of": export_date.isoformat()}
    )
    assert response.status_code == 503 and "MACHINE=laptop" in response.json()["detail"]


def test_a_missing_store_is_unavailable(
    package_dir: Path, export_date: dt.date, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(package_dir, tmp_path / "absent.duckdb", monkeypatch)
    assert _get(client, export_date, 503)["detail"] == "confirmations store unavailable"


def test_as_of_after_the_data_and_the_token(client: TestClient, export_date: dt.date) -> None:
    _get(client, export_date + dt.timedelta(days=1), 422)
    assert (
        client.get("/ui/confirmations", params={"as_of": export_date.isoformat()}).status_code
        == 401
    )


@pytest.mark.parametrize(
    ("status", "verdict", "want"),
    [
        ("checked", "mismatch", "mismatched"),
        ("checked", "matched", "matched"),
        ("checked", "not_checked", "to_check"),
        ("to_check", None, "to_check"),
        ("not_confirmation", None, None),
    ],
)
def test_section_of(status: str, verdict: str | None, want: str | None) -> None:
    assert section_of({"status": status, "verdict": verdict}) == want


def test_a_scoped_buyer_sees_only_assigned_suppliers(
    package_dir: Path, store: Path, export_date: dt.date, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(package_dir, store, monkeypatch)
    every = _get(client, export_date)["items"]
    assigned = next(i["supplier"] for i in every if i["section"] == "mismatched")
    scope = Scope(suppliers=frozenset({assigned}), buyer_codes=frozenset(), items=frozenset())
    app = client.app
    app.dependency_overrides[events_api.scope_of] = lambda: scope  # type: ignore[attr-defined]
    try:
        body = _get(client, export_date)
    finally:
        app.dependency_overrides.clear()  # type: ignore[attr-defined]
    assert body["items"] and {i["supplier"] for i in body["items"]} == {assigned}
    assert sum(body["counts"].values()) == len(body["items"]) < len(every)
