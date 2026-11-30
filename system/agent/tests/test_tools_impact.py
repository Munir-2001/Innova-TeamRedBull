"""expected_arrival, impact and propose_action: parity with the whole-package reference run in
both arrival modes, the what-if override, and the table-driven urgency rules."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from innova_agent.config import get_settings
from innova_agent.tools import expected_arrival, impact, propose_action
from innova_agent.tools._common import MODE_TO_ARRIVAL
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    ArrivalMode,
    ArrivalPart,
    ExpectedArrivalInput,
    ImpactInput,
    ImpactOutput,
    ImpactSummary,
    ProposeActionInput,
    StockAndSupplyOutput,
    SupplierHistoryOutput,
)
from steps.s04_new_date.arrival import delayed_arrivals, reslip
from steps.shared.engine.run import RunResult, run_reference
from steps.shared.engine.schema import EngineConfig
from tests.tools_helpers import (
    Row,
    assert_no_truth,
    event_of_case,
    load_cases,
    make_ctx,
    make_package,
)

MODES: tuple[ArrivalMode, ...] = ("announced", "with_slip")
APP = get_settings()  # the planner-case rules ContractData runs with (25 Nov 2026)
APP_T2 = APP.margin_t2  # what ContractData runs with (MARGIN_T2, default median)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def ctx(package_dir: Path) -> Iterator[ToolContext]:
    context = make_ctx(package_dir)
    yield context
    context.data.close()


@pytest.fixture(scope="module")
def reference(package_dir: Path) -> dict[ArrivalMode, RunResult]:
    return {
        mode: run_reference(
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
        for mode in MODES
    }


def _slip(ctx: ToolContext, event: Row, mode: ArrivalMode) -> Any:
    if mode == "announced":
        return None
    return reslip(ctx.data.reslip_history(), event["po_supplier"], event["as_of"])


def _cfg(ctx: ToolContext, mode: ArrivalMode) -> EngineConfig:
    return EngineConfig(**{**ctx.cfg.__dict__, "arrival": MODE_TO_ARRIVAL[mode]})


# ---------------------------------------------------------------- parity with the reference run
@pytest.mark.parametrize("mode", MODES)
def test_impact_tool_equals_the_reference_run(
    ctx: ToolContext, reference: dict[ArrivalMode, RunResult], mode: ArrivalMode
) -> None:
    result = reference[mode]
    events = {e["event_id"]: e for e in result.impact_events.to_pylist()}
    links_by: dict[int, list[tuple[Any, ...]]] = {}
    for r in result.impact_links.to_pylist():
        links_by.setdefault(int(r["event_id"]), []).append(tuple(r[k] for k in impact.LINK_FIELDS))
    assert len(events) == len(ctx.data.events()) > 0
    for event_id, expected in events.items():
        out = impact.run(ctx, ImpactInput(event_id=event_id, mode=mode))
        assert out.event_id == event_id and out.mode == mode and out.what_if is False
        assert out.as_of == expected["as_of"]
        summary = out.summary.model_dump()
        assert summary == {k: expected[k] for k in impact.SUMMARY_FIELDS}
        actual = sorted(
            tuple(link.model_dump()[k] for k in impact.LINK_FIELDS) for link in out.links
        )
        assert actual == sorted(links_by.get(event_id, []))
        assert_no_truth(out)


@pytest.mark.parametrize("mode", MODES)
def test_expected_arrival_equals_the_engine_arrivals(ctx: ToolContext, mode: ArrivalMode) -> None:
    for event in ctx.data.events():
        out = expected_arrival.run(ctx, ExpectedArrivalInput(event_id=event["event_id"], mode=mode))
        delayed, _ = delayed_arrivals(event, _cfg(ctx, mode), _slip(ctx, event, mode))
        assert [(p.on, p.qty) for p in out.arrivals] == [(d, float(q)) for d, q in delayed]
        assert out.as_of == event["as_of"] and out.d_original == event["d_original"]
        assert out.po_line.key == (event["a"], event["s"], event["n"], event["r"])
        assert out.delay_days == (out.arrivals[-1].on - event["d_original"]).days
        assert out.estimated == (out.shift_days > 0 or event["date_kind"] == "unknown")
        assert_no_truth(out)


@pytest.mark.parametrize("ship_days", [None, 0, 3], ids=["app SHIP_DAYS", "0", "3"])
def test_expected_arrival_ship_date_adds_the_ship_days(
    ctx: ToolContext, cases: dict[str, Any], ship_days: int | None
) -> None:
    if ship_days is not None:
        ctx = ToolContext(data=ctx.data, cfg=replace(ctx.cfg, ship_days=ship_days))
    days = APP.ship_days if ship_days is None else ship_days
    event = event_of_case(ctx, cases, "ship_date")
    assert event["date_kind"] == "ship"
    out = expected_arrival.run(ctx, ExpectedArrivalInput(event_id=event["event_id"]))
    assert out.shift_days == ctx.cfg.ship_days == days and out.estimated is (days > 0)
    assert len(out.arrivals) == 1
    assert out.arrivals[0].on == event["new_date"] + timedelta(days=days)
    plain = event_of_case(ctx, cases, "two_pos_one_item")
    out_plain = expected_arrival.run(ctx, ExpectedArrivalInput(event_id=plain["event_id"]))
    assert out_plain.shift_days == 0 and out_plain.estimated is False
    assert out_plain.arrivals[0].on == plain["new_date"]


def test_expected_arrival_partial_split_gives_two_parts(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "partial_split")
    out = expected_arrival.run(ctx, ExpectedArrivalInput(event_id=event["event_id"]))
    assert len(out.arrivals) == 2 and out.arrivals[0].on < out.arrivals[1].on
    assert out.arrivals[0].qty + out.arrivals[1].qty == pytest.approx(event["qty_used"])
    assert out.delay_days == (out.arrivals[1].on - event["d_original"]).days


def test_with_slip_never_arrives_earlier_than_announced(ctx: ToolContext) -> None:
    shifted = 0
    for event in ctx.data.events():
        a = expected_arrival.run(ctx, ExpectedArrivalInput(event_id=event["event_id"]))
        s = expected_arrival.run(
            ctx, ExpectedArrivalInput(event_id=event["event_id"], mode="with_slip")
        )
        assert s.shift_days >= a.shift_days
        assert all(
            x.on >= y.on and x.qty == y.qty for x, y in zip(s.arrivals, a.arrivals, strict=True)
        )
        shifted += s.shift_days > a.shift_days
    assert shifted > 0, "the synthetic history should give some supplier a re-slip"


def test_unknown_event_is_a_lookup_error(ctx: ToolContext) -> None:
    with pytest.raises(LookupError):
        expected_arrival.run(ctx, ExpectedArrivalInput(event_id=10**9))
    with pytest.raises(LookupError):
        impact.run(ctx, ImpactInput(event_id=10**9))


# ---------------------------------------------------------------- what-if
def _hit_event(ctx: ToolContext, cases: dict[str, Any]) -> Row:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    base = impact.run(ctx, ImpactInput(event_id=event["event_id"]))
    assert base.summary.demands_hit > 0 and base.summary.customer_lines_hit > 0
    return event


def test_what_if_on_the_original_date_removes_the_hit(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = _hit_event(ctx, cases)
    qty = float(event["qty_used"])
    out = impact.run(
        ctx,
        ImpactInput(
            event_id=event["event_id"], arrivals=(ArrivalPart(on=event["d_original"], qty=qty),)
        ),
    )
    assert out.what_if is True and out.arrivals == (ArrivalPart(on=event["d_original"], qty=qty),)
    assert out.summary.demands_hit == 0 and out.summary.proposal == "accept"
    assert out.summary.customer_lines_hit == 0 and out.summary.max_delay_days == 0
    assert out.summary.demands == len(out.links) > 0 and all(not x.hit for x in out.links)


def test_what_if_two_parts_gives_two_arrivals(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = _hit_event(ctx, cases)
    qty = float(event["qty_used"])
    parts = (
        ArrivalPart(on=event["d_original"], qty=qty / 2),
        ArrivalPart(on=event["new_date"], qty=qty / 2),
    )
    out = impact.run(ctx, ImpactInput(event_id=event["event_id"], arrivals=parts))
    base = impact.run(ctx, ImpactInput(event_id=event["event_id"]))
    assert out.what_if is True and out.arrivals == parts
    assert out.summary.demands == base.summary.demands
    assert out.summary.short_qty <= base.summary.short_qty
    assert out.summary.max_delay_days <= base.summary.max_delay_days
    assert_no_truth(out)


def test_what_if_ship_event_takes_the_parts_as_arrivals(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "ship_date")
    on = event["new_date"] + timedelta(days=10)
    out = impact.run(
        ctx,
        ImpactInput(event_id=event["event_id"], arrivals=(ArrivalPart(on=on, qty=5.0),)),
    )
    assert out.arrivals == (ArrivalPart(on=on, qty=5.0),)


def test_what_if_rejects_more_than_two_parts() -> None:
    with pytest.raises(ValueError):
        ImpactInput(
            event_id=1, arrivals=tuple(ArrivalPart(on=date(2025, 7, 1), qty=1.0) for _ in range(3))
        )


# ---------------------------------------------------------------- propose_action
def _impact_output(**summary: Any) -> ImpactOutput:
    base: dict[str, Any] = {
        "item": "C100000A",
        "demands": 3,
        "demands_hit": 0,
        "prod_orders_hit": 0,
        "customer_lines_hit": 0,
        "customers_hit": 0,
        "short_qty": 0.0,
        "worst_slack": None,
        "earliest_due_hit": None,
        "max_delay_days": 0,
        "proposal": "accept",
        "reason": "covered",
        "partial_qty": None,
        "partial_by": None,
        "priority": 0.0,
    }
    return ImpactOutput(
        as_of=date(2025, 6, 16),
        sources=impact.SOURCES,
        event_id=1,
        mode="announced",
        what_if=False,
        arrivals=(ArrivalPart(on=date(2025, 7, 1), qty=10.0),),
        summary=ImpactSummary(**{**base, **summary}),
        links=(),
    )


def _supplier(late_share: float | None) -> SupplierHistoryOutput:
    return SupplierHistoryOutput(
        as_of=date(2025, 6, 16),
        sources=("po_lines", "delay_events"),
        supplier="10000001",
        n_lines=10 if late_share is not None else 0,
        late_share=late_share,
        mean_days_late=3.0 if late_share is not None else None,
        p80_reslip_days=None,
        n_reslip_events=0,
    )


def _supply(stock_known: bool) -> StockAndSupplyOutput:
    return StockAndSupplyOutput(
        as_of=date(2025, 6, 16),
        sources=("po_lines", "stock_projection"),
        item="C100000A",
        stock=5.0 if stock_known else None,
        stock_known=stock_known,
        supply=(),
    )


URGENCY_TABLE: list[tuple[dict[str, Any], float | None, str, str]] = [
    # summary overrides, supplier late_share, urgency, head of the trace
    (
        {"customer_lines_hit": 2, "demands_hit": 3, "proposal": "chase"},
        None,
        "High",
        "customer lines late: 2 -> High",
    ),
    (
        {"customer_lines_hit": 1, "demands_hit": 1, "proposal": "ask_partial"},
        0.0,
        "High",
        "customer lines late: 1 -> High",
    ),
    (
        {"demands_hit": 2, "proposal": "chase"},
        None,
        "Medium",
        "production hit, customers hold: 2 demands -> Medium",
    ),
    (
        {"demands_hit": 2, "proposal": "chase"},
        0.9,
        "Medium",
        "production hit, customers hold: 2 demands -> Medium",
    ),
    ({}, 0.5, "Medium", "supplier late share 0.50 >= 0.50 with 3 demands -> Medium"),
    ({}, 0.49, "Low", "no demand hit -> Low"),
    ({}, None, "Low", "no demand hit -> Low"),
    ({"demands": 0}, 0.9, "Low", "no demand -> Low"),
]


@pytest.mark.parametrize(("summary", "late_share", "urgency", "head"), URGENCY_TABLE)
def test_propose_action_urgency_table(
    ctx: ToolContext, summary: dict[str, Any], late_share: float | None, urgency: str, head: str
) -> None:
    imp = _impact_output(**summary)
    supplier = _supplier(late_share) if late_share is not None else None
    out = propose_action.run(ctx, ProposeActionInput(impact=imp, supplier=supplier))
    assert out.urgency == urgency and out.trace[0] == head
    assert out.trace[-1] == f"action from reference proposal: {imp.summary.proposal}"
    assert out.action == imp.summary.proposal and out.reason == imp.summary.reason
    assert out.priority == imp.summary.priority and out.sources == () and out.event_id == 1
    assert out.partial_qty == imp.summary.partial_qty and out.partial_by == imp.summary.partial_by
    assert_no_truth(out)


def test_propose_action_notes_unknown_stock(ctx: ToolContext) -> None:
    imp = _impact_output(demands_hit=1, proposal="chase")
    unknown = propose_action.run(ctx, ProposeActionInput(impact=imp, supply=_supply(False)))
    assert "stock unknown: worst case" in unknown.trace and unknown.urgency == "Medium"
    assert unknown.trace.index("stock unknown: worst case") == len(unknown.trace) - 2
    known = propose_action.run(ctx, ProposeActionInput(impact=imp, supply=_supply(True)))
    assert "stock unknown: worst case" not in known.trace


def test_propose_action_on_the_whole_package(ctx: ToolContext) -> None:
    high = 0
    for event in ctx.data.events():
        imp = impact.run(ctx, ImpactInput(event_id=event["event_id"]))
        out = propose_action.run(ctx, ProposeActionInput(impact=imp))
        assert out.action == imp.summary.proposal and out.as_of == event["as_of"]
        if imp.summary.customer_lines_hit > 0:
            assert out.urgency == "High"
            high += 1
        elif imp.summary.demands_hit > 0:
            assert out.urgency == "Medium"
        else:
            assert out.urgency == "Low" and out.action == "accept"
    assert high > 0
