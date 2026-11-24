"""Output equality of the speed-ups (docs/reference/perf.md): every optimised path returns exactly
what the former path returned, on the normal synthetic package and on a small real-scale-shaped one.

- `open_contract` loads the tables into memory: the whole reference run, both modes, is equal to
  the run on parquet views
- `ContractData()` (indexed lookups and memos) against `ContractData(fast=False)`: every read,
  and `run_daily_triage` on several days in both modes
- the `engine_tables_for` memo: equal answers, and a caller cannot change a later answer
- the assistant's `item_data`, cut from the day's selection, equals the item's pseudo-event run
  on its own, and so do the answers
- `/ui/events/{key}/links` paging: the default is every link; pages concatenate to it
"""

import shutil
from collections.abc import Iterator
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.assistant.answer import answer
from innova_agent.assistant.context import item_data
from innova_agent.fixtures.chain_scale import ScaleConfig, write_scaled_contract
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools.context import ToolContext
from steps.s01_email_in.package import replace_table
from steps.s08_supplier_score.predicted import select_predicted
from steps.shared.contract import reader
from steps.shared.contract import schema as cs
from steps.shared.data.contract_data import ContractData
from steps.shared.data.lookup import BASELINE, INDEXED
from steps.shared.data.pseudo_data import WithPseudoEvents
from steps.shared.engine import run as reference_run
from steps.shared.engine.schema import EngineConfig
from tests.conftest import TEST_TOKEN

ANCHOR = date(2025, 6, 16)
DAYS = (date(2025, 3, 3), ANCHOR, date(2025, 6, 17), date(2025, 6, 19), date(2025, 11, 3))
QUESTIONS = ("why is this urgent?", "which customers are late?", "what if 3 days earlier?")


@pytest.fixture(scope="module")
def normal_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("eq-normal")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def scaled_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("eq-scaled")
    write_scaled_contract(ScaleConfig(factor=0.01), out)
    return out


@pytest.fixture(params=["normal", "scaled"])
def package(request: pytest.FixtureRequest) -> Path:
    path: Path = request.getfixturevalue(f"{request.param}_dir")
    return path


@pytest.fixture
def pair(package: Path) -> Iterator[tuple[ContractData, ContractData]]:
    with ContractData(package) as fast, ContractData(package, fast=False) as slow:
        yield fast, slow


def _dump(run: DailyRun) -> tuple[Any, ...]:
    return (
        [i.model_dump(mode="json") for i in run.items],
        [t.model_dump(mode="json") for t in run.triage],
        run.summary.model_dump(mode="json"),
        run.impact_events.to_pylist(),
        run.impact_links.to_pylist(),
    )


# ---- the reference run: tables in memory vs parquet views -------------------------------------
@pytest.mark.parametrize("arrival", ["announced", "risk"])
def test_reference_run_is_equal_on_loaded_tables(
    package: Path, arrival: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = EngineConfig(arrival="risk" if arrival == "risk" else "announced")
    fast = reference_run.run_reference(package, cfg)
    monkeypatch.setattr(
        reference_run, "open_contract", partial(reader.open_contract, materialize=False)
    )
    slow = reference_run.run_reference(package, cfg)
    for name in ("events", "links", "impact_links", "impact_events"):
        assert getattr(fast, name).to_pylist() == getattr(slow, name).to_pylist(), name
    assert (fast.checks, fast.backtest) == (slow.checks, slow.backtest)


def test_open_contract_materialises_tables(normal_dir: Path) -> None:
    _package, con = reader.open_contract(normal_dir)
    try:
        kinds = dict(
            con.execute("SELECT table_name, table_type FROM information_schema.tables").fetchall()
        )
    finally:
        con.close()
    assert kinds["po_lines"] == "BASE TABLE"


# ---- ContractData: every read ------------------------------------------------------------------
def _codes(data: ContractData, sql: str) -> list[Any]:
    return [row[0] for row in data._con.execute(sql).fetchall()]


def test_po_line_reads_are_equal(pair: tuple[ContractData, ContractData]) -> None:
    fast, slow = pair
    assert fast._src() is INDEXED and slow._src() is BASELINE  # each path reads its own source
    keys = fast._con.execute("SELECT a, s, n, r FROM po_lines ORDER BY ALL LIMIT 300").fetchall()
    for day in (date(2025, 2, 3), ANCHOR):
        for a, s, n, r in keys:
            key = (f" {a}", s or "", n.lower(), f"{r} ")  # normalised like the contract
            assert fast.po_line(key, day) == slow.po_line(key, day)
        for n in _codes(fast, "SELECT DISTINCT n FROM po_lines ORDER BY 1 LIMIT 40"):
            assert fast.find_po_lines(n, None, day) == slow.find_po_lines(n, None, day)
        for item in _codes(fast, "SELECT DISTINCT item FROM po_lines ORDER BY 1 LIMIT 60"):
            assert fast.open_po_lines(item.lower(), day) == slow.open_po_lines(item, day)
            n = _codes(fast, f"SELECT min(n) FROM po_lines WHERE item = '{item}'")[0]
            assert fast.find_po_lines(n, item, day) == slow.find_po_lines(n, item, day)


def test_supplier_stock_and_risk_reads_are_equal(pair: tuple[ContractData, ContractData]) -> None:
    fast, slow = pair
    suppliers = _codes(fast, "SELECT DISTINCT supplier FROM po_lines ORDER BY 1 LIMIT 40")
    items = _codes(fast, "SELECT DISTINCT item FROM stock_projection ORDER BY 1 LIMIT 40")
    for day in (date(2025, 1, 2), date(2025, 6, 13), ANCHOR, date(2025, 12, 31)):
        for supplier in suppliers:  # the memo answers later days from one read
            assert fast.received_lines(supplier, day) == slow.received_lines(supplier, day)
        for item in [*items, "NO-SUCH-ITEM"]:
            assert fast.stock(item, day) == slow.stock(item, day)
            assert fast.stock(f" {item.lower()}", day) == slow.stock(item, day)  # memo hit
        for scored_by in ("tuned_train_only", "v2_final_in_sample"):
            assert fast.risk_scores(day, scored_by) == slow.risk_scores(day, scored_by)
            assert fast.risk_scores(day, scored_by) == slow.risk_scores(day, scored_by)


def test_risk_memo_returns_copies(normal_dir: Path) -> None:
    with ContractData(normal_dir) as data:
        first = data.risk_scores(ANCHOR)
        first[0]["p_late"] = -1.0
        assert data.risk_scores(ANCHOR)[0]["p_late"] != -1.0


# ---- the daily run -----------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["announced", "with_slip"])
def test_daily_runs_are_equal(pair: tuple[ContractData, ContractData], mode: str) -> None:
    fast, slow = pair
    options = PipelineOptions(mode="with_slip" if mode == "with_slip" else "announced")
    for day in DAYS:
        assert _dump(run_daily_triage(fast, day, options)) == _dump(
            run_daily_triage(slow, day, options)
        ), day


def test_engine_tables_memo_is_equal_and_safe(pair: tuple[ContractData, ContractData]) -> None:
    fast, slow = pair
    events = [s.event for s in select_predicted(fast, ANCHOR, PipelineOptions()).lines]
    assert events
    first = fast.engine_tables_for(events)
    first[0][0]["item"] = "CHANGED"
    for rows in first[1].values():
        rows.clear()
    assert fast.engine_tables_for(events) == slow.engine_tables_for(events)
    assert fast.engine_tables_for([]) == ([], {}, {})


def test_engine_tables_memo_is_bounded(normal_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from steps.shared.data import contract_data

    monkeypatch.setattr(contract_data, "MEMO_SIZE", 2)
    with ContractData(normal_dir) as data:
        events = [s.event for s in select_predicted(data, ANCHOR, PipelineOptions()).lines]
        for k in range(1, 5):
            data.engine_tables_for(events[:k])
        assert len(data._pseudo) == 2


# ---- reload_delay_events (simulate --source store): equal to opening the package again ---------
def _engine_reads(data: ContractData) -> tuple[Any, ...]:
    events = data.events()
    ids = [int(e["event_id"]) for e in events]
    return (
        events,
        {i: data.links(i) for i in ids},
        {i: data.other_supply(i) for i in ids},
        {i: data.stock_supply(i) for i in ids},
        data.reslip_history(),
    )


def _variants(table: pa.Table) -> list[tuple[str, pa.Table]]:
    """The delay_events of a store simulation's days: a prefix that grows, a row that changes
    (new date: one event's row differs, the ids stay), the same table twice."""
    rows, schema = table.to_pylist(), table.schema
    cut = sorted(r["sent_date"] for r in rows)[len(rows) // 2]
    changed = [dict(r) for r in rows]
    changed[len(rows) // 3]["new_date"] += timedelta(days=3)
    return [
        ("first half", pa.Table.from_pylist([r for r in rows if r["sent_date"] <= cut], schema)),
        ("all", table),
        ("one row changed", pa.Table.from_pylist(changed, schema)),
        ("the same again", pa.Table.from_pylist(changed, schema)),
        ("none", table.slice(0, 0)),
        ("all again", table),
    ]


@pytest.mark.parametrize("stock_mode", ["off", "on"])
def test_reload_delay_events_equals_a_fresh_open(
    package: Path, tmp_path: Path, stock_mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = tmp_path / "package"
    shutil.copytree(package / cs.CONTRACT_DIR, copy / cs.CONTRACT_DIR)
    cfg = EngineConfig(stock_mode="on" if stock_mode == "on" else "off")
    built: list[int] = []
    real = ContractData._run_engine

    def counted(self: ContractData, events: pa.Table) -> Any:
        built.append(events.num_rows)
        return real(self, events)

    monkeypatch.setattr(ContractData, "_run_engine", counted)
    original = pq.read_table(copy / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file)
    with ContractData(copy, cfg) as data:
        data.events()
        for name, table in _variants(original):
            replace_table(copy, cs.DELAY_EVENTS.name, table)
            data.reload_delay_events()
            built.clear()
            with ContractData(copy, cfg) as fresh:
                assert _engine_reads(data) == _engine_reads(fresh), name
                for day in (ANCHOR, date(2025, 6, 19)):
                    want = _dump(run_daily_triage(fresh, day))
                    assert _dump(run_daily_triage(data, day)) == want, (name, day)
            # the reloaded package ran the engine on the new rows only (first), then the fresh one
            # on all of them
            if name == "one row changed":
                assert built[:2] == [1, table.num_rows]
            if name == "the same again":
                assert built[0] == table.num_rows


# ---- the assistant: the item's data cut from the day's selection --------------------------------
def test_item_data_equals_the_item_run_alone(normal_dir: Path) -> None:
    options = PipelineOptions()
    with ContractData(normal_dir) as data:
        run = run_daily_triage(data, ANCHOR, options)
        predicted = [i for i in run.items if i.source == "predicted"]
        assert predicted
        selection = select_predicted(data, ANCHOR, options)
        for item in predicted[:12]:
            ours = item_data(data, ANCHOR, item, options)
            event = next(s.event for s in selection.lines if s.event["event_id"] == item.event_id)
            alone = WithPseudoEvents.build(data, [event])
            i = item.event_id
            assert ours.events() == alone.events()
            assert (ours.event(i), ours.links(i), ours.other_supply(i)) == (
                alone.event(i),
                alone.links(i),
                alone.other_supply(i),
            )
            for question in QUESTIONS:
                got = answer(ToolContext(data=ours), item, question, as_of=ANCHOR)
                want = answer(ToolContext(data=alone), item, question, as_of=ANCHOR)
                assert got.model_dump() == want.model_dump()
        announced = next(i for i in run.items if i.source == "announced")
        assert item_data(data, ANCHOR, announced, options) is data


# ---- the links endpoint: paging ----------------------------------------------------------------
@pytest.fixture
def client(normal_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(normal_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def test_links_paging(client: TestClient) -> None:
    headers = {"X-Internal-Token": TEST_TOKEN}
    params = {"as_of": ANCHOR.isoformat()}
    cards = client.get("/ui/events", headers=headers, params=params).json()["items"]
    totals = {
        c["key"]: client.get(f"/ui/events/{c['key']}/links", headers=headers, params=params).json()
        for c in cards
    }
    key = max(totals, key=lambda k: totals[k]["total"])
    url = f"/ui/events/{key}/links"
    full = totals[key]
    assert full["total"] == len(full["items"]) > 1
    pages: list[Any] = []
    for offset in range(0, full["total"], 2):
        page = client.get(url, headers=headers, params={**params, "offset": offset, "limit": 2})
        assert page.json()["total"] == full["total"]
        pages += page.json()["items"]
    assert pages == full["items"]
    beyond = client.get(url, headers=headers, params={**params, "offset": full["total"]})
    assert beyond.json()["items"] == []
    bad = client.get(url, headers=headers, params={**params, "limit": 0})
    assert bad.status_code == 422
