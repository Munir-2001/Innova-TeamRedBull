"""Stock through the runners (#1): the whole-package run, `ContractData`, the daily run with its
predicted pseudo-events and the impact tool, on the synthetic package. Off = no stock read and
five null columns; on = the same reading everywhere."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from innova_agent import cli
from innova_agent.config import get_settings
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools import impact
from innova_agent.tools.context import ToolContext
from innova_agent.tools.impact import SUMMARY_FIELDS
from innova_agent.tools.models import ArrivalPart, ImpactInput
from steps.s05_stock_and_other_supply.stock import STOCK_NOTES, StockReading
from steps.s09_proposal.proposal import ACCEPT_STOCK_REASON
from steps.shared.data.contract_data import ContractData
from steps.shared.engine.run import REPORT_FILE, RunResult, run_reference
from steps.shared.engine.schema import STOCK_EVENT_COLUMNS, EngineConfig
from tests.tools_helpers import event_of_case, load_cases, make_package

APP_T2 = get_settings().margin_t2
OFF = EngineConfig(margin_t2=APP_T2, stock_mode="off")
ON = replace(OFF, stock_mode="on")
Row = dict[str, Any]


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def off(package_dir: Path) -> RunResult:
    return run_reference(package_dir, OFF)


@pytest.fixture(scope="module")
def on(package_dir: Path) -> RunResult:
    return run_reference(package_dir, ON)


@pytest.fixture(scope="module")
def data_on(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir, ON) as adapter:
        yield adapter


def _by_id(result: RunResult) -> dict[int, Row]:
    return {int(r["event_id"]): r for r in result.impact_events.to_pylist()}


def _event_id(result: RunResult, cases: dict[str, Any], case: str) -> int:
    email = str(cases[case]["email_id"])
    (event,) = [e for e in result.events.to_pylist() if e["email_id"] == email]
    return int(event["event_id"])


# ---- off: nothing read, nothing changed ------------------------------------------------------
def test_off_leaves_the_five_columns_null_and_reports_no_stock(off: RunResult) -> None:
    for column in STOCK_EVENT_COLUMNS:
        assert off.impact_events.column(column).null_count == off.impact_events.num_rows
    assert off.stock == ()


def _boom(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("the stock table was opened with STOCK_MODE=off")


def test_off_never_opens_the_stock_table(
    package_dir: Path, off: RunResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every stock read of the runners goes through these names: with the mode off none runs."""
    for name in ("stock_readings", "stock_span"):
        monkeypatch.setattr(f"steps.shared.engine.run.{name}", _boom)
    monkeypatch.setattr("steps.shared.data.contract_data.stock_readings", _boom)

    again = run_reference(package_dir, OFF)
    assert again.impact_events.equals(off.impact_events)
    with ContractData(package_dir, OFF) as data:
        day = max(e["as_of"] for e in data.events())
        run = run_daily_triage(data, day)  # announced and predicted items
        assert run.items and all(i.impact.summary.stock_note is None for i in run.items)
        some = data.events()[0]
        assert data.stock_supply(int(some["event_id"])) is None
        assert data.stock_readings_for([some]) == {}


def test_on_does_open_it(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("steps.shared.engine.run.stock_readings", _boom)
    with pytest.raises(AssertionError, match="STOCK_MODE=off"):
        run_reference(package_dir, ON)


# ---- on: the whole-package run ---------------------------------------------------------------
def test_on_changes_only_what_stock_explains(off: RunResult, on: RunResult) -> None:
    """Events and links are the same tables; an event with unknown or no usable stock keeps its
    row; an event that used stock never gets a later cover."""
    assert on.events.equals(off.events) and on.links.equals(off.links)
    before, after = _by_id(off), _by_id(on)
    assert before.keys() == after.keys()
    used = 0
    for event_id, row in after.items():
        assert row["stock_note"] in STOCK_NOTES
        if not row["stock_qty"]:
            same = {k: v for k, v in row.items() if k not in STOCK_EVENT_COLUMNS}
            assert same == {k: v for k, v in before[event_id].items() if k in same}
        else:
            used += 1
            assert row["demands"] == before[event_id]["demands"]
    assert 0 < used < len(after)
    notes = {r["stock_note"] for r in after.values()}
    assert "ok" in notes and any(n.startswith("unknown_") for n in notes)


def test_stock_covered_is_no_longer_short(
    off: RunResult, on: RunResult, cases: dict[str, Any]
) -> None:
    """The twin of `test_stock_covered_is_still_short_because_phase_0_reads_no_stock`: the
    generator puts more stock on hand than every demand of the item."""
    event_id = _event_id(on, cases, "stock_covered")
    before, after = _by_id(off)[event_id], _by_id(on)[event_id]

    assert before["demands_hit"] > 0 and before["short_qty"] > 0
    assert (after["demands_hit"], after["short_qty"]) == (0, 0.0)
    assert (after["proposal"], after["reason"]) == ("accept", ACCEPT_STOCK_REASON)
    assert after["stock_note"] == "ok" and after["stock_day"] <= after["as_of"]
    assert after["stock_qty"] >= sum(
        r["qty_needed"]
        for r in on.impact_links.to_pylist()
        if r["event_id"] == event_id and r["level"] == 1
    )


@pytest.mark.parametrize(
    ("case", "note"), [("stock_unknown", "unknown_no_row"), ("stock_short", "ok")]
)
def test_unknown_and_zero_stock_keep_the_worst_case(
    off: RunResult, on: RunResult, cases: dict[str, Any], case: str, note: str
) -> None:
    event_id = _event_id(on, cases, case)
    before, after = _by_id(off)[event_id], _by_id(on)[event_id]

    assert after["stock_note"] == note
    assert after["stock_qty"] == (None if note.startswith("unknown") else 0.0)
    assert {k: after[k] for k in before if k not in STOCK_EVENT_COLUMNS} == {
        k: v for k, v in before.items() if k not in STOCK_EVENT_COLUMNS
    }


def test_report_names_the_mode_and_counts_the_notes(
    package_dir: Path, tmp_path: Path, on: RunResult
) -> None:
    facts = dict(on.stock)
    notes = {k: v for k, v in facts.items() if k.startswith("stock_note = ")}
    assert sum(notes.values()) == on.events.num_rows
    assert facts["stock table: first snapshot"] <= facts["stock table: last day"]
    assert facts["events with stock known"] == notes.get("stock_note = ok", 0) + notes.get(
        "stock_note = negative", 0
    )

    args = ["impact-run", "--data-dir", str(package_dir), "--margin-t2", APP_T2]
    assert cli.main([*args, "--out", str(tmp_path / "on"), "--stock", "on"]) == 0
    assert cli.main([*args, "--out", str(tmp_path / "default")]) == 0
    assert cli.main([*args, "--out", str(tmp_path / "off"), "--stock", "off"]) == 0
    text_on = (tmp_path / "on" / REPORT_FILE).read_text("utf-8")
    text_off = (tmp_path / "off" / REPORT_FILE).read_text("utf-8")
    text_default = (tmp_path / "default" / REPORT_FILE).read_text("utf-8")
    assert text_default == text_on  # stock on is the default (27 Nov 2026)
    assert "overlap net; item po_line; backfilled rows read; warehouses all)" in text_on
    assert "- stock: on (reconstructed stock, our estimate; max age 3 working days" in text_on
    assert "## Stock (our estimate)" in text_on and "| stock_note = ok |" in text_on
    assert "- stock: off (never read" in text_off and "## Stock" not in text_off


def test_the_overdue_switch_reaches_the_report(package_dir: Path, tmp_path: Path) -> None:
    args = ["impact-run", "--data-dir", str(package_dir), "--out", str(tmp_path / "o")]
    assert cli.main([*args, "--stock", "on", "--no-stock-overdue"]) == 0
    assert "overdue open demand ignored" in (tmp_path / "o" / REPORT_FILE).read_text("utf-8")


# ---- on: ContractData, the daily run, the tool ------------------------------------------------
def test_contract_data_serves_the_run_s_readings(on: RunResult, data_on: ContractData) -> None:
    for event_id, row in _by_id(on).items():
        reading = data_on.stock_supply(event_id)
        assert reading is not None
        assert (reading.on_hand, reading.day, reading.note) == (
            row["stock_on_hand"],
            row["stock_day"],
            row["stock_note"],
        )
    with ContractData(data_on.package.root.parent, ON, fast=False) as slow:
        assert all(slow.stock_supply(i) == data_on.stock_supply(i) for i in _by_id(on))


def test_the_daily_run_equals_the_whole_package_run(on: RunResult, data_on: ContractData) -> None:
    expected = _by_id(on)
    seen = 0
    for day in sorted({e["as_of"] for e in data_on.events()}):
        run = run_daily_triage(data_on, day, PipelineOptions(include_predicted=False))
        for item in run.items:
            want = expected[item.event_id]
            assert item.impact.summary.model_dump() == {k: want[k] for k in SUMMARY_FIELDS}
            seen += 1
        for column in STOCK_EVENT_COLUMNS:
            got = dict(
                zip(
                    run.impact_events.column("event_id").to_pylist(),
                    run.impact_events.column(column).to_pylist(),
                    strict=True,
                )
            )
            assert got == {i: expected[i][column] for i in got}
    assert seen == len(expected)


def test_predicted_events_get_stock_too(data_on: ContractData, cases: dict[str, Any]) -> None:
    anchor = date.fromisoformat(cases["risk_predicted"]["as_of"])
    run = run_daily_triage(data_on, anchor)
    predicted = [i for i in run.items if i.source == "predicted"]

    assert predicted
    assert all(i.impact.summary.stock_note in STOCK_NOTES for i in predicted)
    assert any(i.impact.summary.stock_note == "ok" for i in predicted)
    for item in predicted:
        summary = item.impact.summary
        if summary.stock_day is not None:
            assert summary.stock_day <= anchor


def test_pseudo_readings_come_from_the_same_reader(data_on: ContractData) -> None:
    """An event row given back as a pseudo-event reads the stock its own event read."""
    event = next(e for e in data_on.events() if data_on.stock_supply(int(e["event_id"])))
    twin = {**event, "event_id": 900_000_001}

    assert data_on.stock_readings_for([twin]) == {
        900_000_001: data_on.stock_supply(int(event["event_id"]))
    }
    assert data_on.stock_readings_for([]) == {}


def test_the_what_if_keeps_the_stock(data_on: ContractData, cases: dict[str, Any]) -> None:
    ctx = ToolContext(data=data_on)
    event = event_of_case(ctx, cases, "stock_covered")
    event_id = int(event["event_id"])
    reading = data_on.stock_supply(event_id)
    assert isinstance(reading, StockReading) and reading.usable

    plain = impact.run(ctx, ImpactInput(event_id=event_id))
    later = ArrivalPart(on=event["new_date"] + timedelta(days=60), qty=float(event["qty_used"]))
    what_if = impact.run(ctx, ImpactInput(event_id=event_id, arrivals=(later,)))

    for output in (plain, what_if):
        assert output.summary.stock_qty == reading.usable
        assert output.summary.stock_note == "ok" and output.summary.demands_hit == 0
    assert what_if.what_if and not plain.what_if
