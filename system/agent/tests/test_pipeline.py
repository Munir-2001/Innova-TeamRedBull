"""`run_daily_triage` (#11): parity with the reference run, the fixed tool order, the predicted-late
path, ranking, drafts, as_of safety and determinism. Synthetic package only; assertions on counts,
keys and dates (no rows are printed)."""

import shutil
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from innova_agent.config import get_settings
from innova_agent.fixtures.chain_tables import RISK_IN_SAMPLE_SET
from innova_agent.pipeline.chain import needs_draft
from innova_agent.pipeline.models import (
    PIPELINE_TOOL_ORDER,
    TRIAGE_TOOL_ORDER,
    DailyRun,
    DayItem,
    Source,
    rank_key,
)
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.pipeline.triage import lowest_confidence
from innova_agent.tools._common import MODE_TO_ARRIVAL
from innova_agent.tools.context import ToolTrace
from innova_agent.tools.impact import SUMMARY_FIELDS
from innova_agent.tools.models import ArrivalMode, Confidence
from steps.pipeline.build_links import build_links
from steps.s05_stock_and_other_supply.supply import other_supply
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE, select_predicted, slip_days
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import open_contract
from steps.shared.data.base import HONEST_SET, norm_key
from steps.shared.data.contract_data import ContractData
from steps.shared.engine.run import RunResult, run_reference
from steps.shared.engine.schema import (
    EVENT_COLUMNS,
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    EngineConfig,
    arrow_schema,
)
from tests.tools_helpers import assert_no_truth, load_cases, make_package

MODES: tuple[ArrivalMode, ...] = ("announced", "with_slip")
APP = get_settings()  # the planner-case rules ContractData runs with (25 Nov 2026)
APP_T2 = APP.margin_t2  # what ContractData runs with (MARGIN_T2, default median)
ANNOUNCED_ONLY = PipelineOptions(include_predicted=False)
BEFORE_HONEST_SET = date(2025, 3, 10)  # the honest set starts in April


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as adapter:
        yield adapter


@pytest.fixture(scope="module")
def anchor(cases: dict[str, Any]) -> date:
    return date.fromisoformat(cases["risk_predicted"]["as_of"])


@pytest.fixture(scope="module")
def anchor_run(data: ContractData, anchor: date) -> DailyRun:
    return run_daily_triage(data, anchor)


def _days(data: ContractData) -> list[date]:
    return sorted({e["as_of"] for e in data.events()})


def _key(item: DayItem) -> tuple[str, str, str, str]:
    return norm_key(item.event.po_line.key)


def _predicted(run: DailyRun) -> list[DayItem]:
    return [i for i in run.items if i.source == "predicted"]


# ---------------------------------------------------------------- parity with the reference
@pytest.mark.parametrize("mode", MODES)
def test_announced_items_equal_the_reference_run(
    package_dir: Path, data: ContractData, mode: ArrivalMode
) -> None:
    ref: RunResult = run_reference(
        package_dir,
        EngineConfig(
            arrival=MODE_TO_ARRIVAL[mode],
            margin_t2=APP_T2,
            past_due_demand=APP.past_due_demand,
            overdue_supply=APP.overdue_supply,
            need_date_basis=APP.need_date_basis,
            need_date_lines=APP.need_date_lines,
            sibling_supply=APP.sibling_supply,
            need_date_moves=APP.need_date_moves,
            ship_days=APP.ship_days,
        ),
    )
    ref_events = {int(e["event_id"]): e for e in ref.impact_events.to_pylist()}
    truth_free = [c for c, _ in IMPACT_LINK_COLUMNS if not c.startswith("t_")]
    ref_links: dict[int, list[tuple[Any, ...]]] = {}
    for row in ref.impact_links.to_pylist():
        ref_links.setdefault(int(row["event_id"]), []).append(tuple(row[c] for c in truth_free))
    seen = 0
    for day in _days(data):
        run = run_daily_triage(data, day, PipelineOptions(mode=mode, include_predicted=False))
        for item in run.items:
            expected = ref_events[item.event_id]
            assert item.source == "announced" and item.as_of == day == expected["as_of"]
            assert item.impact.summary.model_dump() == {k: expected[k] for k in SUMMARY_FIELDS}
        ids = {i.event_id for i in run.items}
        got = sorted(tuple(r[c] for c in truth_free) for r in run.impact_links.to_pylist())
        assert got == sorted(t for i in ids for t in ref_links.get(i, []))
        assert sorted(run.impact_events.column("event_id").to_pylist()) == sorted(ids)
        seen += len(ids)
    assert seen == len(ref_events) > 0


def test_announced_items_do_not_depend_on_the_predicted_list(
    data: ContractData, anchor: date, anchor_run: DailyRun
) -> None:
    alone = run_daily_triage(data, anchor, ANNOUNCED_ONLY)
    announced = [i for i in anchor_run.items if i.source == "announced"]
    assert sorted(announced, key=rank_key) == list(alone.items) and alone.items


def test_run_tables_have_the_engine_shapes_and_no_truth(anchor_run: DailyRun) -> None:
    assert anchor_run.impact_events.schema == arrow_schema(IMPACT_EVENT_COLUMNS)
    assert anchor_run.impact_links.schema == arrow_schema(IMPACT_LINK_COLUMNS)
    assert anchor_run.impact_events.num_rows == len(anchor_run.items)
    assert anchor_run.impact_links.num_rows == sum(len(i.impact.links) for i in anchor_run.items)
    for column in ("t_prod_completed", "t_customer_shipped"):
        assert anchor_run.impact_links.column(column).null_count == anchor_run.impact_links.num_rows
    for item in anchor_run.items:
        assert_no_truth(item)


# ---------------------------------------------------------------- the fixed order
def test_tools_are_called_in_the_fixed_order(data: ContractData, anchor: date) -> None:
    traces: list[ToolTrace] = []
    run = run_daily_triage(data, anchor, traces=traces)
    assert run.summary.announced > 0 and run.summary.predicted > 0
    expected: list[str] = [t for _ in run.triage for t in TRIAGE_TOOL_ORDER]
    order = {e: n for n, t in enumerate(run.triage) for e in t.event_ids}
    announced = sorted(
        (i for i in run.items if i.source == "announced"),
        key=lambda i: (order[i.event_id], i.event_id),
    )
    predicted = sorted(_predicted(run), key=lambda i: i.predicted.rank if i.predicted else 0)
    for item in announced + predicted:
        chain = item.tools_called[len(TRIAGE_TOOL_ORDER) :] if item.source == "announced" else None
        tools = chain if chain is not None else item.tools_called
        full = PIPELINE_TOOL_ORDER if item.draft is not None else PIPELINE_TOOL_ORDER[:-1]
        assert tools == full
        if item.source == "announced":
            assert item.tools_called[: len(TRIAGE_TOOL_ORDER)] == TRIAGE_TOOL_ORDER
        expected += list(tools)
    assert [t.tool for t in traces] == expected
    assert all(t.ok for t in traces)


@pytest.mark.parametrize(
    ("confidences", "lowest"),
    [
        ([], "low"),
        (["high"], "high"),
        (["high", "medium"], "medium"),
        (["medium", "low", "high"], "low"),
    ],
)
def test_link_confidence_is_the_lowest_candidate(
    confidences: list[Confidence], lowest: Confidence
) -> None:
    assert lowest_confidence(confidences) == lowest


@pytest.mark.parametrize(
    ("action", "confidence", "source", "drafted"),
    [
        # no impact found: still a draft (confirm in writing, keep the original date), 29 Nov 2026
        ("accept", "high", "announced", True),
        ("accept", "high", "predicted", False),
        ("accept", "medium", "announced", False),
        ("chase", "high", "announced", True),
        ("chase", "high", "predicted", True),
        ("ask_partial", "high", "announced", True),
        ("chase_and_reconfirm_customers", "medium", "announced", False),
        ("chase", "low", "announced", False),
    ],
)
def test_needs_draft(action: str, confidence: Confidence, source: Source, drafted: bool) -> None:
    assert needs_draft(action, confidence, source) is drafted


def test_drafts_only_for_actions_on_high_links(data: ContractData, cases: dict[str, Any]) -> None:
    medium_day = next(
        e["as_of"] for e in data.events() if e["email_id"] == cases["medium_confidence"]["email_id"]
    )
    items = [i for d in (medium_day, date(2025, 6, 16)) for i in run_daily_triage(data, d).items]
    assert any(i.link_by_hand for i in items) and any(i.draft is not None for i in items)
    for item in items:
        # every action on a high link is drafted, "no impact found" (accept) included
        if item.link_confidence != "high" or (
            item.proposal.action == "accept" and item.source == "predicted"
        ):
            assert item.draft is None and "draft_supplier_email" not in item.tools_called
        else:
            assert item.draft is not None and item.draft.draft_only is True
            assert item.draft.drafted is True


# ---------------------------------------------------------------- predicted-late lines
def test_risk_predicted_line_is_selected_first(anchor_run: DailyRun, cases: dict[str, Any]) -> None:
    case = cases["risk_predicted"]
    first = [i for i in _predicted(anchor_run) if i.predicted and i.predicted.rank == 1]
    assert len(first) == 1
    item = first[0]
    assert item.predicted is not None and item.predicted.p_late == case["p_late"] == 0.85
    assert _key(item) == norm_key((case["a"], case["s"], case["n"], case["r"]))
    assert item.predicted.scored_by == HONEST_SET
    assert anchor_run.summary.risk_scoring_date == item.predicted.as_of
    assert anchor_run.summary.risk_selection == "top_k=50"


def test_pseudo_events_have_their_own_ids_and_the_estimate(anchor_run: DailyRun) -> None:
    for item in _predicted(anchor_run):
        assert item.event_id >= PREDICTED_EVENT_ID_BASE and item.key == f"predicted-{item.event_id}"
        assert item.predicted is not None and item.event.line_no == item.predicted.rank
        assert item.event.email_id == f"risk:{item.predicted.as_of.isoformat()}"
        assert item.event.event_type == "predicted_late" and item.event.date_kind == "arrival"
        assert item.event.d_original is not None and item.link_by_hand is False
        days = slip_days(item.predicted.expected_slip_days)
        assert item.event.new_date == item.event.d_original + timedelta(days=days)
        assert item.as_of == anchor_run.as_of


@pytest.mark.parametrize(
    ("slip", "days"), [(None, 1), (0.0, 1), (0.2, 1), (1.0, 1), (3.0, 3), (11.9, 12)]
)
def test_slip_days(slip: float | None, days: int) -> None:
    assert slip_days(slip) == days


def test_top_k_and_p_min_select(data: ContractData, anchor: date) -> None:
    few = select_predicted(data, anchor, PipelineOptions(risk_top_k=5))
    assert 0 < len(few.lines) <= 5 and [s.predicted.rank for s in few.lines] == [1, 2, 3, 4, 5]
    assert select_predicted(data, anchor, PipelineOptions(risk_top_k=0)).lines == ()
    options = PipelineOptions(risk_selection="p_min", risk_p_min=0.5)
    by_p = select_predicted(data, anchor, options)
    scores = data.risk_scores(anchor)
    assert by_p.lines and all(s.predicted.p_late >= 0.5 for s in by_p.lines)
    assert len(by_p.lines) <= sum(float(s["p_late"]) >= 0.5 for s in scores)
    run = run_daily_triage(data, anchor, options)
    assert run.summary.risk_selection == "p_min=0.5" and run.summary.predicted == len(by_p.lines)


def test_announced_line_is_not_predicted(data: ContractData, cases: dict[str, Any]) -> None:
    case = cases["ship_date"]  # scored on the anchor Monday, its email comes three days later
    a, s, n, r = (str(k) for k in case["po_line"])
    key = norm_key((a, s, n, r))
    event = next(e for e in data.events() if e["email_id"] == case["email_id"])
    monday = date.fromisoformat(cases["risk_predicted"]["as_of"])
    keys = lambda day: {_key(i) for i in _predicted(run_daily_triage(data, day))}  # noqa: E731
    assert monday < event["as_of"] and key in keys(monday)
    assert key not in keys(event["as_of"])
    for day in (monday, event["as_of"]):
        announced = {norm_key((e["a"], e["s"], e["n"], e["r"])) for e in data.events()
                     if e["as_of"] <= day}  # fmt: skip
        assert not announced & keys(day)


def test_line_received_before_as_of_is_not_predicted(data: ContractData) -> None:
    monday = date(2025, 4, 7)
    before = {_key(i) for i in _predicted(run_daily_triage(data, monday))}
    received = []
    for item in _predicted(run_daily_triage(data, monday)):
        line = data.po_line(item.event.po_line.key, data.export_date)
        if line and line["d_received"] and monday < line["d_received"] <= monday + timedelta(6):
            received.append((_key(item), line["d_received"]))
    assert received  # a predicted line received later in the same week
    key, day = received[0]
    after = _predicted(run_daily_triage(data, day))
    assert key in before and key not in {_key(i) for i in after}
    for item in after:
        row = data.po_line(item.event.po_line.key, day)
        assert row is not None and not row["received"]


def test_pseudo_demands_come_from_the_engine(data: ContractData, anchor: date) -> None:
    real_ids = [int(e["event_id"]) for e in data.events()]
    before = {i: data.links(i) for i in real_ids}
    other_before = {i: data.other_supply(i) for i in real_ids}
    events = [s.event for s in select_predicted(data, anchor, PipelineOptions()).lines]
    shaped, links, other = data.engine_tables_for(events)
    assert [int(e["event_id"]) for e in shaped] == [int(e["event_id"]) for e in events]
    _package, con = open_contract(data.package.root.parent)
    try:
        table = pa_events(events)
        expected_links = build_links(con, table, data.config).to_pylist()
        expected_other = other_supply(con, table).to_pylist()
    finally:
        con.close()
    got = sorted(_tuple(r) for rows in links.values() for r in rows)
    assert got == sorted(_tuple(r) for r in expected_links) and got
    got_other = sorted((i, a, q) for i, arr in other.items() for a, q in arr)
    want_other = sorted(
        (int(r["event_id"]), r["arr"], float(r["qty"])) for r in expected_other if r["arr"]
    )
    assert got_other == want_other
    assert {i: data.links(i) for i in real_ids} == before
    assert {i: data.other_supply(i) for i in real_ids} == other_before
    assert data.engine_tables_for([]) == ([], {}, {})


def pa_events(events: list[dict[str, Any]]) -> pa.Table:
    schema = arrow_schema(EVENT_COLUMNS)
    return pa.Table.from_pylist(
        [{n: e.get(n) for n in schema.names} for e in events], schema=schema
    )


def _tuple(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(str(row[k]) for k in sorted(row))


def test_include_predicted_false_gives_announced_only(data: ContractData, anchor: date) -> None:
    run = run_daily_triage(data, anchor, ANNOUNCED_ONLY)
    assert run.items and all(i.source == "announced" for i in run.items)
    assert run.summary.predicted == 0 and run.summary.risk_scoring_date is None


def test_no_risk_scores_table_gives_no_predicted(
    package_dir: Path, anchor: date, tmp_path: Path
) -> None:
    shutil.copytree(package_dir / cs.CONTRACT_DIR, tmp_path / cs.CONTRACT_DIR)
    (tmp_path / cs.CONTRACT_DIR / cs.RISK_SCORES.file).unlink()
    with ContractData(tmp_path) as copy:
        run = run_daily_triage(copy, anchor)
    assert run.summary.predicted == 0 and run.summary.announced > 0


def test_default_set_is_the_honest_one(data: ContractData) -> None:
    honest = run_daily_triage(data, BEFORE_HONEST_SET)
    assert honest.summary.predicted == 0 and honest.summary.risk_scoring_date is None
    options = PipelineOptions(risk_scored_by=RISK_IN_SAMPLE_SET)
    in_sample = run_daily_triage(data, BEFORE_HONEST_SET, options)
    assert in_sample.summary.predicted > 0
    assert all(
        i.predicted and i.predicted.scored_by == RISK_IN_SAMPLE_SET for i in _predicted(in_sample)
    )


# ---------------------------------------------------------------- ranking
RANK_TABLE: list[tuple[str, str, float | None, float]] = [
    # (key, urgency, worst margin, priority) in the expected order
    ("announced-5", "High", -10.0, 1.0),
    ("announced-3", "High", -2.0, 9.0),
    ("announced-1", "High", -2.0, 3.0),  # same urgency, margin, priority: key decides
    ("predicted-1000001", "High", -2.0, 3.0),
    ("announced-2", "High", None, 50.0),
    ("announced-9", "Medium", -30.0, 0.5),
    ("announced-8", "Medium", None, 2.0),
    ("announced-7", "Medium", None, 1.0),
    ("announced-4", "Low", None, 0.0),
]


def _variant(base: DayItem, key: str, urgency: str, margin: float | None, prio: float) -> DayItem:
    summary = base.impact.summary.model_copy(update={"worst_slack": margin})
    return base.model_copy(
        update={
            "key": key,
            "impact": base.impact.model_copy(update={"summary": summary}),
            "proposal": base.proposal.model_copy(update={"urgency": urgency, "priority": prio}),
        }
    )


def test_rank_key_orders_urgency_margin_priority_key(anchor_run: DailyRun) -> None:
    base = anchor_run.items[0]
    items = [_variant(base, *row) for row in RANK_TABLE]
    shuffled = items[::-1][1::2] + items[::-1][0::2]
    assert [i.key for i in sorted(shuffled, key=rank_key)] == [row[0] for row in RANK_TABLE]


def test_run_items_are_ranked(anchor_run: DailyRun) -> None:
    assert list(anchor_run.items) == sorted(anchor_run.items, key=rank_key)
    summary = anchor_run.summary
    assert summary.announced + summary.predicted == len(anchor_run.items)
    assert (
        sum(summary.by_urgency.values())
        == sum(summary.by_proposal.values())
        == summary.announced + summary.predicted
    )


# ---------------------------------------------------------------- as_of safety and determinism
def test_a_day_never_reads_a_later_email(data: ContractData) -> None:
    for day in _days(data)[:10]:
        run = run_daily_triage(data, day)
        assert all(t.as_of == day for t in run.triage)
        assert all(i.as_of == day and i.event.as_of == day for i in run.items)
        later = {e["email_id"] for e in data.events() if e["as_of"] > day}
        assert not later & {t.email_id for t in run.triage}


def test_two_runs_are_equal(data: ContractData, anchor: date, anchor_run: DailyRun) -> None:
    again = run_daily_triage(data, anchor)
    assert again.items == anchor_run.items and again.summary == anchor_run.summary
    assert again.impact_links.equals(anchor_run.impact_links)


def test_an_overdue_predicted_line_arrives_after_the_run_day() -> None:
    """An open line past its original date cannot arrive before tomorrow: the estimate is
    max(d_original + slip, as_of + 1 day)."""
    from datetime import date as _date
    from datetime import timedelta as _td

    from steps.s08_supplier_score.predicted import pseudo_event

    as_of = _date(2025, 6, 16)
    line = {
        "a": "2025",
        "s": "",
        "n": "1",
        "r": "1",
        "item": "X",
        "supplier": "19010001",
        "qty": 5.0,
        "qty_received": None,
        "d_original": as_of - _td(days=20),
    }
    score = {"as_of": as_of, "expected_slip_days": 4.0}
    row = pseudo_event(score, line, as_of, rank=1)
    assert row["new_date"] == as_of + _td(days=1)
    assert row["slip_days_vs_original"] == 21
    later = {**line, "d_original": as_of + _td(days=10)}
    assert pseudo_event(score, later, as_of, rank=1)["new_date"] == as_of + _td(days=14)
