"""The nightly's analytics step (`steps/shared/nightly/analytics.py`): `current` holds the contract
package AND the app's analytics store, so the API and the web work with DATA_DIR = current.

Synthetic stand-ins only: the ERP source is the synthetic package behind views, the mbox and the
model card are invented (tests/nightly_helpers.py). "Real" is a copy with its flags flipped.
"""

import json
import os
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow.parquet as pq
import pytest
import yaml
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.cli import main
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.machine import MachineLockError
from innova_agent.readmodel.store import (
    ANALYTICS_DB,
    EMAIL_FILES,
    MANIFEST,
    PREDICTIONS_FILE,
    DataStore,
)
from innova_agent.whereami import describe
from steps.shared.contract import schema as cs
from steps.shared.data.base import HONEST_SET
from steps.shared.nightly.analytics import build_store
from steps.shared.nightly.config import load_config
from tests.conftest import TEST_TOKEN, _clear_caches
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    at,
    build_erp_source,
    export_section,
    train_card,
    write_mbox,
)

AS_OF = date(2025, 6, 16)
HEADERS = {"X-Internal-Token": TEST_TOKEN, "X-User-Id": "1"}
STORE_FILES = (ANALYTICS_DB, *EMAIL_FILES.values(), PREDICTIONS_FILE, MANIFEST)


@pytest.fixture(scope="module")
def original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def current(original: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """`<output_root>/current` after a full nightly run (export, extract, score, analytics)."""
    root = tmp_path_factory.mktemp("nightly")
    source = build_erp_source(original, root / "erp.duckdb")
    card = train_card(original, root / "model")
    mbox = write_mbox(
        root / "in.mbox",
        [FakeMail("<r1@s.example.test>", "s@s.example.test", "Ritardo", "Nuova data", at(AS_OF))],
    )
    raw: dict[str, Any] = {
        "output_root": "out",
        "export": export_section(source, skip=("risk_scores",)),
        "extract": {"mailbox": {"kind": "mbox", "path": mbox.name}, "own_domains": [OWN_DOMAIN]},
        "score": {"model_card": str(card)},
    }
    config = root / "nightly.yaml"
    config.write_text(yaml.safe_dump(raw), encoding="utf-8")
    assert main(["nightly", "--config", str(config), "--as-of", AS_OF.isoformat()]) == 0
    return load_config(config).current


def test_current_holds_the_package_and_the_store(current: Path) -> None:
    assert current.is_symlink()
    for rel in (f"{cs.CONTRACT_DIR}/{cs.MANIFEST}", *STORE_FILES):
        assert (current / rel).is_file(), rel
    manifest = json.loads((current / MANIFEST).read_text("utf-8"))
    package = json.loads((current / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    assert manifest["synthetic"] is package["synthetic"] is True
    assert manifest["export_date"] == package["export_date"] == AS_OF.isoformat()


def test_whereami_sees_both_markers(current: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_DIR", str(current))
    _clear_caches()
    from innova_agent.config import get_settings

    report = describe(get_settings())
    assert report.allowed
    assert sum("synthetic" in line for line in report.lines) >= 2


@pytest.mark.parametrize("table", ["po_lines", "production_orders", "production_components"])
def test_store_tables_equal_the_package(current: Path, table: str) -> None:
    with duckdb.connect(str(current / ANALYTICS_DB), read_only=True) as con:
        stored = con.sql(f"SELECT * FROM {table}").to_arrow_table()  # noqa: S608 - fixed names
    package = pq.read_table(current / cs.CONTRACT_DIR / f"{table}.parquet")
    assert stored.equals(package.cast(stored.schema))


def test_the_chain_links_production_to_customers(current: Path) -> None:
    with duckdb.connect(str(current / ANALYTICS_DB), read_only=True) as con:
        rows, linked, orders = con.execute(
            "SELECT count(*), count(customer_line), count(DISTINCT (a, s, n, r)) "
            "FROM prod_customer_chain"
        ).fetchone() or (0, 0, 0)
    production = pq.read_metadata(current / cs.CONTRACT_DIR / "production_orders.parquet")
    assert orders == production.num_rows and rows >= orders and linked > 0


def test_emails_come_from_the_delay_events(current: Path) -> None:
    events = pq.read_table(current / cs.CONTRACT_DIR / "delay_events.parquet")
    emails = pq.read_table(current / EMAIL_FILES["emails"])
    assert emails.num_rows == len(set(events.column("email_id").to_pylist()))
    assert set(emails.column("subject").to_pylist()) == {None}  # no text in the store
    assert set(emails.column("body").to_pylist()) == {None}


def test_predictions_are_the_honest_set_with_their_date(current: Path) -> None:
    scores = pq.read_table(current / cs.CONTRACT_DIR / cs.RISK_SCORES.file)
    honest = [s for s in scores.column("scored_by").to_pylist() if s == HONEST_SET]
    predictions = pq.read_table(current / PREDICTIONS_FILE)
    assert predictions.num_rows == len(honest) > 0
    assert "scored_on" in predictions.column_names


@pytest.mark.parametrize("before", [True, False])
def test_store_reads_only_scores_known_at_as_of(current: Path, before: bool) -> None:
    """A score dated after as_of never reaches a line (as_of rule)."""
    first = min(pq.read_table(current / PREDICTIONS_FILE).column("scored_on").to_pylist())
    as_of = date.fromordinal(first.toordinal() - 1) if before else AS_OF
    store = DataStore(current)
    try:
        scored = [f for f in store.load_facts(as_of) if f.score is not None]
    finally:
        store.close()
    assert (len(scored) == 0) is before


def test_no_email_after_as_of_reaches_a_line(current: Path) -> None:
    store = DataStore(current)
    try:
        early = date(2025, 3, 1)
        facts = store.load_facts(early)
    finally:
        store.close()
    assert facts and all(e.sent_on <= early for f in facts for e in f.emails)
    assert any(f.emails for f in facts)


def test_the_build_is_deterministic(current: Path, tmp_path: Path) -> None:
    copy = tmp_path / "pkg"
    shutil.copytree(current / cs.CONTRACT_DIR, copy / cs.CONTRACT_DIR)
    build_store(copy)
    for rel in [*EMAIL_FILES.values(), PREDICTIONS_FILE]:
        assert pq.read_table(copy / rel).equals(pq.read_table(current / rel)), rel
    with (
        duckdb.connect(str(copy / ANALYTICS_DB), read_only=True) as a,
        duckdb.connect(str(current / ANALYTICS_DB), read_only=True) as b,
    ):
        for table in ("po_lines", "prod_customer_chain"):
            sql = f"SELECT * FROM {table}"  # noqa: S608 - fixed names
            assert a.sql(sql).to_arrow_table().equals(b.sql(sql).to_arrow_table()), table


@pytest.mark.parametrize(("machine", "opens"), [("laptop", False), ("silver", True)])
def test_a_store_built_from_a_real_package_is_real(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: str, opens: bool
) -> None:
    copy = tmp_path / "pkg"
    shutil.copytree(current / cs.CONTRACT_DIR, copy / cs.CONTRACT_DIR)
    manifest = copy / cs.CONTRACT_DIR / cs.MANIFEST
    loaded = json.loads(manifest.read_text("utf-8"))
    manifest.write_text(json.dumps({**loaded, "synthetic": False}), encoding="utf-8")
    build_store(copy)
    assert json.loads((copy / MANIFEST).read_text("utf-8"))["synthetic"] is False
    monkeypatch.setenv("MACHINE", machine)
    if opens:
        DataStore(copy).close()
    else:
        with pytest.raises(MachineLockError):
            DataStore(copy)


# ---- the API on DATA_DIR = current --------------------------------------------------------------
@pytest.fixture
def client(current: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(current))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, headers=HEADERS, params={"as_of": AS_OF.isoformat(), **params})
    assert response.status_code == 200, (path, response.text)
    return response.json()


ENDPOINTS: list[tuple[str, dict[str, Any]]] = [
    ("/ui/meta", {}),
    ("/ui/events-meta", {}),
    ("/ui/events", {}),
    ("/ui/demo-cases", {}),
    ("/lines", {"scope": "at_risk"}),
    ("/lines", {"scope": "open"}),
    ("/lines", {"scope": "all"}),
    ("/customer-deliveries", {}),
    ("/search", {"q": "1"}),
    ("/planners", {}),
    ("/settings/overview", {}),
]


@pytest.mark.parametrize(("path", "params"), ENDPOINTS)
def test_every_endpoint_answers_on_current(
    client: TestClient, path: str, params: dict[str, Any]
) -> None:
    _get(client, path, **params)


def test_details_answer_on_current(client: TestClient) -> None:
    events = _get(client, "/ui/events")["items"]
    assert events
    key = events[0]["key"]
    _get(client, f"/ui/events/{key}")
    _get(client, f"/ui/events/{key}/links")
    lines = _get(client, "/lines", scope="all")["items"]
    assert lines
    assert _get(client, f"/lines/{lines[0]['key']}")
    with_email = [ln for ln in lines if ln.get("last_email")]
    assert with_email  # the delay emails reach Orders at risk
    _get(client, f"/emails/{with_email[0]['last_email']['email_id']}")


def test_meta_spans_the_package(client: TestClient) -> None:
    meta = _get(client, "/ui/meta")
    assert meta["data_end"] == AS_OF.isoformat() and meta["synthetic"] is True


def test_os_symlink_target_is_a_package(current: Path) -> None:
    assert os.readlink(current).startswith("packages")
