"""`reference.impact`: the per-event loop of `build_impact_v0.py`, on hand-built synthetic rows."""

from copy import deepcopy
from datetime import date, timedelta
from typing import Any

import pytest

from steps.pipeline.impact_event import impact_event
from steps.s04_new_date.arrival import (
    Reslip,
    arrival_shift,
    delayed_arrivals,
    quantile_cont,
    reslip,
)
from steps.s05_stock_and_other_supply.allocate import allocate
from steps.s05_stock_and_other_supply.shortage import DEMAND_ORDER, demand_order
from steps.s09_proposal.proposal import ACCEPT_REASON, CHASE_REASON, NO_DEMAND_REASON
from steps.shared.engine.schema import (
    EVENT_COLUMNS,
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    LINK_COLUMNS,
    STOCK_EVENT_COLUMNS,
    EngineConfig,
)

D = date
AS_OF = D(2026, 1, 10)
ORIGINAL = D(2026, 1, 20)
NEW = D(2026, 2, 10)
HORIZON_END = D(2026, 6, 9)  # as_of + 150
CFG = EngineConfig()
RISK = EngineConfig(arrival="risk")
SUPPLIER = "21001010"

Row = dict[str, Any]
NO_STOCK: Row = dict.fromkeys(STOCK_EVENT_COLUMNS)  # the stock columns: null with STOCK_MODE=off


def ev(**over: Any) -> Row:
    row: Row = dict.fromkeys(c for c, _ in EVENT_COLUMNS)
    row.update(
        event_id=1,
        email_id="m1",
        line_no=1,
        as_of=AS_OF,
        event_type="delay",
        event_scope="line",
        match_confidence="high",
        a="2026",
        s="",
        n="900",
        r="1",
        item="ITEM-A",
        po_supplier=SUPPLIER,
        qty_used=100.0,
        po_qty=100.0,
        d_original=ORIGINAL,
        new_date=NEW,
        date_kind="arrival",
        slip_days_vs_original=21,
        split_status="none",
    )
    row.update(over)
    return row


def link(**over: Any) -> Row:
    row: Row = dict.fromkeys(c for c, _ in LINK_COLUMNS)
    row.update(
        event_id=1,
        as_of=AS_OF,
        delayed_item="ITEM-A",
        level=1,
        need_item="ITEM-A",
        demand_source="as_built",
        pa="2026",
        ps="",
        pn="100",
        pr="1",
        prod_code="H2026 /1",
        prod_item="SUB-1",
        prod_qty=1.0,
        p_order=D(2026, 1, 2),
        d_plan_start=D(2026, 1, 25),
        d_plan_end=D(2026, 1, 26),
        subcontracted=False,
        qty_needed=10.0,
        need_date=D(2026, 1, 25),
        partly_issued=False,
        ca="2026",
        cn="500",
        cr="1",
        customer="2100101",
        customer_item="UNIT-1",
        customer_qty=1.0,
        customer_due=D(2026, 2, 1),
        customer_link_source="as_built",
        mrp_agrees_as_built=None,
        both_links=False,
        confidence="high",
    )
    row.update(over)
    return row


def by_pn(rows: list[Row]) -> dict[str, Row]:
    return {r["pn"]: r for r in rows}


# ---- reslip -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], None),
        ([4.0], 4.0),
        ([1.0, 5.0, 10.0], 8.0),  # pos 1.6 -> 5 + 0.6 * 5
        ([10.0, 1.0, 5.0], 8.0),  # unsorted
        ([0.0, 10.0], 8.0),  # pos 0.8
        ([-3.0, -1.0], -1.4),
    ],
)
def test_quantile_cont_matches_duckdb_linear_interpolation(
    values: list[float], expected: float | None
) -> None:
    out = quantile_cont(values, 0.8)

    if expected is None:
        assert out is None
    else:
        assert out == pytest.approx(expected)


def test_reslip_uses_only_history_received_before_as_of() -> None:
    history = [
        (SUPPLIER, D(2025, 6, 1), D(2025, 6, 2)),  # +1
        (SUPPLIER, D(2025, 7, 1), D(2025, 7, 6)),  # +5
        (SUPPLIER, D(2025, 8, 1), D(2025, 8, 11)),  # +10
        (SUPPLIER, D(2026, 1, 1), D(2026, 1, 10)),  # received on as_of: not known
        (SUPPLIER, D(2026, 1, 5), D(2026, 3, 1)),  # received after as_of: hindsight
        (SUPPLIER, D(2025, 9, 1), None),  # still open
        ("21001020", D(2025, 5, 1), D(2025, 4, 30)),  # -1, another supplier
    ]

    out = reslip(history, SUPPLIER, AS_OF)

    assert out.supplier_p80 == pytest.approx(8.0)
    assert out.supplier_n == 3
    assert out.all_p80 == pytest.approx(7.0)


def test_reslip_without_supplier_or_history() -> None:
    assert reslip([], SUPPLIER, AS_OF) == Reslip(None, 0, None)
    history = [(SUPPLIER, D(2025, 6, 1), D(2025, 6, 4))]
    assert reslip(history, None, AS_OF) == Reslip(None, 0, 3.0)
    assert reslip(history, "21001099", AS_OF) == Reslip(None, 0, 3.0)


# ---- arrivals ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("date_kind", "cfg", "reslip_", "expected_days"),
    [
        pytest.param("arrival", CFG, None, 0, id="arrival adds nothing"),
        pytest.param("ship", CFG, None, 3, id="ship adds ship_days"),
        pytest.param("unknown", CFG, None, 0, id="unknown adds nothing"),
        pytest.param("arrival", CFG, Reslip(8.0, 5, 2.0), 0, id="announced ignores the re-slip"),
        pytest.param("arrival", RISK, Reslip(8.0, 3, 2.0), 8, id="risk: supplier p80, 3 events"),
        pytest.param("arrival", RISK, Reslip(8.0, 2, 2.0), 2, id="risk: < 3 events -> all"),
        pytest.param("arrival", RISK, Reslip(None, 0, 2.0), 2, id="risk: no supplier p80 -> all"),
        pytest.param("arrival", RISK, Reslip(-4.0, 3, 2.0), 0, id="risk: negative p80 -> 0"),
        pytest.param("arrival", RISK, Reslip(None, 0, None), 0, id="risk: no history -> 0"),
        pytest.param("arrival", RISK, None, 0, id="risk: reslip not given -> 0"),
        pytest.param("ship", RISK, Reslip(2.9, 3, 0.0), 5, id="risk: ship + truncated p80"),
    ],
)
def test_arrival_shift(
    date_kind: str, cfg: EngineConfig, reslip_: Reslip | None, expected_days: int
) -> None:
    assert arrival_shift(ev(date_kind=date_kind), cfg, reslip_).days == expected_days


def test_delayed_arrivals_single_line_and_base() -> None:
    delayed, base = delayed_arrivals(ev(), CFG, None)

    assert delayed == [(NEW, 100.0)]
    assert base == [(ORIGINAL, 100.0)]


@pytest.mark.parametrize(
    ("over", "expected_qty"),
    [
        ({"qty_used": 40.0, "po_qty": 100.0}, 40.0),
        ({"qty_used": None, "po_qty": 100.0}, 100.0),
        ({"qty_used": None, "po_qty": None}, 0.0),
    ],
)
def test_delayed_arrivals_qty_fallback(over: Row, expected_qty: float) -> None:
    delayed, base = delayed_arrivals(ev(**over), CFG, None)

    assert delayed == [(NEW, expected_qty)]
    assert base == [(ORIGINAL, expected_qty)]


def test_delayed_arrivals_partial_split_gives_two_arrivals() -> None:
    split = ev(
        split_status="split",
        qty_now=40.0,
        date_now=D(2026, 1, 25),
        qty_later=60.0,
        date_later=D(2026, 2, 5),
    )

    delayed, base = delayed_arrivals(split, CFG, None)

    assert delayed == [(D(2026, 1, 25), 40.0), (D(2026, 2, 5), 60.0)]
    assert base == [(ORIGINAL, 100.0)]


def test_delayed_arrivals_split_fallbacks_and_shift() -> None:
    split = ev(split_status="split", qty_now=40.0, date_now=D(2026, 1, 25), date_kind="ship")

    delayed, _ = delayed_arrivals(split, CFG, None)

    # later qty = q - qty_now, later date = new_date; both arrivals + ship days
    assert delayed == [(D(2026, 1, 28), 40.0), (D(2026, 2, 13), 60.0)]


def test_delayed_arrivals_split_without_now_fields_is_one_arrival() -> None:
    delayed, _ = delayed_arrivals(ev(split_status="split", qty_now=40.0), CFG, None)

    assert delayed == [(NEW, 100.0)]


def test_delayed_arrivals_split_later_qty_never_negative() -> None:
    split = ev(split_status="split", qty_now=150.0, date_now=D(2026, 1, 25))

    delayed, _ = delayed_arrivals(split, CFG, None)

    assert delayed == [(D(2026, 1, 25), 150.0), (NEW, 0.0)]


# ---- the fan-out ------------------------------------------------------------------------------


def fan_out_links() -> list[Row]:
    """1 delayed line -> 3 production orders -> 4 customer lines (one order ships to two)."""
    return [
        link(pn="100", cn="500", customer="2100101", qty_needed=25.0),
        link(pn="100", cn="501", customer="2100101", qty_needed=25.0),
        link(pn="101", cn="502", customer="2100102", qty_needed=25.0),
        link(pn="102", cn="503", customer="2100103", qty_needed=25.0),
    ]


def test_fan_out_counts_and_proposal() -> None:
    out_links, event = impact_event(ev(), fan_out_links(), [], CFG)

    assert [r["delay_days"] for r in out_links] == [16, 16, 16, 16]
    assert all(r["cover_base"] == ORIGINAL and r["cover_new"] == NEW for r in out_links)
    assert all(r["new_completion"] == D(2026, 2, 11) for r in out_links)
    assert all(r["customer_slack"] == -10 and r["hit"] for r in out_links)
    assert event == {
        "event_id": 1,
        "as_of": AS_OF,
        "item": "ITEM-A",
        "demands": 4,
        "demands_hit": 4,
        "prod_orders_hit": 3,
        "customer_lines_hit": 4,
        "customers_hit": 3,
        "short_qty": 100.0,
        "worst_slack": -10,
        "earliest_due_hit": D(2026, 2, 1),
        "max_delay_days": 16,
        "proposal": "chase_and_reconfirm_customers",
        "reason": "4 customer lines would ship late.",
        "partial_qty": 100.0,
        "partial_by": D(2026, 1, 25),
        "priority": 5.667,  # (1 + 4) * (1 + 16) / 15
        "max_delay_working_days": 12,  # Mon 26 Jan -> Wed 11 Feb 2026
        "value_customers_late": None,  # the hand-built links carry no line value
        "value_po_delayed": None,
        "already_short_demands": None,  # PAST_DUE_DEMAND=include (parity)
        "already_short_qty": None,
        "accept_until": D(2026, 1, 25),  # the first need: arriving any later hits it
        **NO_STOCK,
        "uncertainty": None,
    }


def test_output_keys_match_the_column_lists_exactly() -> None:
    out_links, event = impact_event(ev(), fan_out_links(), [], CFG)

    assert all(tuple(r) == tuple(c for c, _ in IMPACT_LINK_COLUMNS) for r in out_links)
    assert tuple(event) == tuple(c for c, _ in IMPACT_EVENT_COLUMNS)
    _, no_demand = impact_event(ev(), [], [], CFG)
    assert tuple(no_demand) == tuple(c for c, _ in IMPACT_EVENT_COLUMNS)


def test_impact_event_is_deterministic_and_leaves_inputs_alone() -> None:
    event, links, other = ev(), fan_out_links(), [(D(2026, 1, 30), 10.0)]
    frozen = deepcopy((event, links, other))

    first = impact_event(event, links, other, CFG)
    second = impact_event(event, links, other, CFG)

    assert first == second
    assert (event, links, other) == frozen


# ---- allocation with and without the delay ----------------------------------------------------


def test_common_part_only_the_extra_shortage_is_blamed() -> None:
    event = ev(qty_used=10.0)
    links = [
        link(pn="A", qty_needed=10.0, need_date=D(2026, 1, 5)),  # short in both runs
        link(pn="C", qty_needed=10.0, need_date=D(2026, 1, 25)),  # short only with the delay
        link(pn="B", qty_needed=10.0, need_date=D(2026, 3, 1)),  # uncovered in both runs
    ]
    other = [(D(2026, 1, 15), 10.0)]

    out_links, event_row = impact_event(event, links, other, CFG)

    rows = by_pn(out_links)
    assert (rows["A"]["cover_base"], rows["A"]["cover_new"]) == (D(2026, 1, 15), D(2026, 1, 15))
    assert (rows["C"]["cover_base"], rows["C"]["cover_new"]) == (ORIGINAL, NEW)
    assert (rows["B"]["cover_base"], rows["B"]["cover_new"]) == (None, None)
    assert {k: r["delay_days"] for k, r in rows.items()} == {"A": 0, "C": 16, "B": 0}
    assert {k: r["hit"] for k, r in rows.items()} == {"A": False, "C": True, "B": False}
    assert event_row["demands_hit"] == 1
    assert event_row["short_qty"] == 10.0


def test_stock_unknown_a_need_before_the_original_date_gets_only_the_extra_days() -> None:
    links = [link(need_date=D(2026, 1, 15), qty_needed=10.0)]

    out_links, _ = impact_event(ev(), links, [], CFG)

    # short 5 days in the baseline, 26 with the delay: blamed for 21 = new - original
    assert out_links[0]["delay_days"] == 21
    assert out_links[0]["cover_base"] == ORIGINAL


def test_uncovered_demand_counts_from_the_cover_horizon() -> None:
    # a split that announces less than the line (40 + 20 < 100) leaves the demand uncovered
    split = ev(
        split_status="split",
        qty_now=40.0,
        date_now=D(2026, 1, 25),
        qty_later=20.0,
        date_later=D(2026, 2, 5),
    )
    links = [link(qty_needed=100.0, need_date=D(2026, 2, 1))]

    out_links, _ = impact_event(split, links, [], CFG)

    # base: covered on the original date (short 0); new: never (short = horizon end - need)
    assert out_links[0]["cover_base"] == ORIGINAL
    assert out_links[0]["cover_new"] is None
    assert out_links[0]["delay_days"] == (HORIZON_END - D(2026, 2, 1)).days == 128


def test_two_pos_for_one_item_other_supply_on_time_means_accept() -> None:
    other = [(D(2026, 1, 22), 100.0)]

    out_links, event = impact_event(ev(), [link(qty_needed=50.0)], other, CFG)

    assert out_links[0]["cover_new"] == D(2026, 1, 22)
    assert out_links[0]["delay_days"] == 0
    assert (event["proposal"], event["reason"]) == ("accept", ACCEPT_REASON)
    assert event["priority"] == 0.001  # (1 + 0) * (1 + 0) / 999


def test_partial_split_second_arrival_covers_the_later_need() -> None:
    split = ev(
        split_status="split",
        qty_now=40.0,
        date_now=D(2026, 1, 25),
        qty_later=60.0,
        date_later=D(2026, 2, 5),
    )
    links = [
        link(pn="early", qty_needed=40.0, need_date=D(2026, 1, 25)),
        link(pn="late", qty_needed=40.0, need_date=D(2026, 1, 30)),
    ]

    out_links, _ = impact_event(split, links, [], CFG)

    rows = by_pn(out_links)
    assert rows["early"]["cover_new"] == D(2026, 1, 25)
    assert rows["early"]["delay_days"] == 0
    assert rows["late"]["cover_new"] == D(2026, 2, 5)
    assert rows["late"]["delay_days"] == 6


def test_ship_date_kind_pushes_the_cover_by_ship_days() -> None:
    _, by_arrival = impact_event(ev(date_kind="arrival"), [link()], [], CFG)
    out_links, by_ship = impact_event(ev(date_kind="ship"), [link()], [], CFG)

    assert out_links[0]["cover_new"] == D(2026, 2, 13)
    assert by_ship["max_delay_days"] == by_arrival["max_delay_days"] + CFG.ship_days


def test_risk_mode_adds_the_known_reslip_announced_does_not() -> None:
    history = [(SUPPLIER, D(2025, m, 1), D(2025, m, 6)) for m in (6, 7, 8)]  # p80 = 5
    known = reslip(history, SUPPLIER, AS_OF)

    announced_links, _ = impact_event(ev(), [link()], [], CFG, known)
    risk_links, _ = impact_event(ev(), [link()], [], RISK, known)

    assert announced_links[0]["cover_new"] == NEW
    assert risk_links[0]["cover_new"] == D(2026, 2, 15)
    assert risk_links[0]["delay_days"] == announced_links[0]["delay_days"] + 5


def test_level1_rows_without_need_date_are_dropped_and_bom_rows_at_any_level_are_demands() -> None:
    links = [
        link(pn="no-need", need_date=None),
        link(level=3, demand_source="bom", pa=None, pn=None, d_plan_end=None),
    ]

    out_links, event = impact_event(ev(), links, [], CFG)

    assert len(out_links) == 1
    assert out_links[0]["demand_source"] == "bom"
    assert out_links[0]["delay_days"] == 16
    assert event["demands"] == 1


# ---- higher levels ----------------------------------------------------------------------------


def test_parent_is_late_by_the_child_overshoot_minus_the_baseline() -> None:
    links = [
        link(pn="child", prod_item="SUB-1"),  # delay 16, new completion 11 Feb
        link(
            pn="parent",
            level=2,
            need_item="SUB-1",
            prod_item="UNIT-1",
            need_date=D(2026, 1, 28),
            d_plan_end=D(2026, 2, 5),
            customer_due=D(2026, 2, 10),
        ),
        link(
            pn="parent-late-already",
            level=2,
            need_item="SUB-1",
            prod_item="UNIT-2",
            need_date=D(2026, 1, 24),
            d_plan_end=D(2026, 2, 5),
            customer_due=D(2026, 3, 1),
        ),
        link(pn="unrelated", level=2, need_item="OTHER", d_plan_end=D(2026, 2, 5)),
    ]

    out_links, event = impact_event(ev(), links, [], CFG)

    rows = by_pn(out_links)
    assert set(rows) == {"child", "parent", "parent-late-already", "unrelated"}
    assert rows["parent"]["delay_days"] == 14  # (11 Feb - 28 Jan) - 0
    assert rows["parent"]["new_completion"] == D(2026, 2, 19)
    assert rows["parent"]["customer_slack"] == -9
    assert (rows["parent"]["cover_base"], rows["parent"]["cover_new"]) == (None, None)
    assert rows["parent-late-already"]["delay_days"] == 16  # 18 - 2 already late in the baseline
    assert rows["unrelated"]["delay_days"] == 0
    assert rows["unrelated"]["hit"] is False
    assert event["demands"] == 4
    assert event["prod_orders_hit"] == 3


def test_propagation_chains_through_level_three_and_stops_at_an_empty_level() -> None:
    chained = [
        link(pn="child", prod_item="SUB-1"),
        link(pn="mid", level=2, need_item="SUB-1", prod_item="SUB-2", d_plan_end=D(2026, 2, 5)),
        link(
            pn="top",
            level=3,
            need_item="SUB-2",
            prod_item="UNIT-1",
            need_date=D(2026, 2, 6),
            d_plan_end=D(2026, 2, 20),
        ),
    ]
    out_links, _ = impact_event(ev(), chained, [], CFG)
    rows = by_pn(out_links)
    assert rows["mid"]["delay_days"] == 16  # 11 Feb vs need 25 Jan, baseline 1 day late
    assert rows["mid"]["new_completion"] == D(2026, 2, 21)
    assert rows["top"]["delay_days"] == 15  # 21 Feb vs need 6 Feb, baseline 0

    gap = [chained[0], chained[2]]  # level 3 without a level 2
    out_links, event = impact_event(ev(), gap, [], CFG)
    # reference: the climb breaks at the first empty level, later rows are not reported
    assert [r["pn"] for r in out_links] == ["child"]
    assert event["demands"] == 1


def test_parent_without_need_date_or_without_plan_end() -> None:
    links = [
        link(pn="child", prod_item="SUB-1"),
        link(pn="no-need", level=2, need_item="SUB-1", need_date=None),
        link(pn="no-end", level=2, need_item="SUB-1", d_plan_end=None, need_date=D(2026, 1, 28)),
    ]

    out_links, _ = impact_event(ev(), links, [], CFG)

    rows = by_pn(out_links)
    assert rows["no-need"]["delay_days"] == 0
    assert rows["no-end"]["delay_days"] == 14
    assert rows["no-end"]["new_completion"] is None
    assert rows["no-end"]["customer_slack"] is None


# ---- customer slack ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        pytest.param({}, -10, id="as_built: due - new completion"),
        pytest.param({"customer_due": D(2026, 3, 1)}, 18, id="positive slack is not late"),
        pytest.param(
            {"demand_source": "bom", "d_plan_end": None, "pa": None},
            -16,
            id="bom: minus delay days, no production order needed",
        ),
        pytest.param({"customer_due": None}, None, id="no due date -> None"),
        pytest.param({"d_plan_end": None}, None, id="as_built without plan end -> None"),
        pytest.param({"customer_link_source": "already_shipped"}, None, id="already shipped"),
        pytest.param({"customer_link_source": "none"}, None, id="no customer link"),
        pytest.param({"customer_link_source": "mrp"}, -10, id="mrp link counts"),
        pytest.param({"customer_link_source": None}, -10, id="missing source counts"),
    ],
)
def test_customer_slack_rules(over: Row, expected: int | None) -> None:
    out_links, _ = impact_event(ev(), [link(**over)], [], CFG)

    assert out_links[0]["customer_slack"] == expected


def test_bom_slack_is_zero_without_delay() -> None:
    bom = link(demand_source="bom", need_date=D(2026, 3, 1), d_plan_end=None)

    out_links, _ = impact_event(ev(), [bom], [(D(2026, 2, 1), 100.0)], CFG)

    assert out_links[0]["delay_days"] == 0
    assert out_links[0]["customer_slack"] == 0


# ---- proposal branches ------------------------------------------------------------------------


def test_no_links_gives_the_fixed_accept_row() -> None:
    out_links, event = impact_event(ev(), [], [(D(2026, 1, 1), 5.0)], CFG)

    assert out_links == []
    assert event == {
        "event_id": 1,
        "as_of": AS_OF,
        "item": "ITEM-A",
        "demands": 0,
        "demands_hit": 0,
        "prod_orders_hit": 0,
        "customer_lines_hit": 0,
        "customers_hit": 0,
        "short_qty": 0.0,
        "worst_slack": None,
        "earliest_due_hit": None,
        "max_delay_days": 0,
        "proposal": "accept",
        "reason": NO_DEMAND_REASON,
        "partial_qty": None,
        "partial_by": None,
        "priority": 0.0,
        "max_delay_working_days": 0,
        "value_customers_late": 0.0,
        "value_po_delayed": None,
        "already_short_demands": None,
        "already_short_qty": None,
        "accept_until": None,
        **NO_STOCK,
        "uncertainty": None,
    }


def test_accept_when_nothing_is_hit() -> None:
    _, event = impact_event(ev(), [link(need_date=D(2026, 3, 1))], [], CFG)

    assert (event["proposal"], event["reason"]) == ("accept", ACCEPT_REASON)
    assert (event["partial_qty"], event["partial_by"]) == (None, None)
    assert (event["worst_slack"], event["earliest_due_hit"]) == (None, None)


def test_ask_partial_when_needs_before_the_new_date_are_smaller_than_the_line() -> None:
    links = [
        link(pn="100", qty_needed=30.0, need_date=D(2026, 2, 1)),
        link(pn="101", qty_needed=20.0, need_date=D(2026, 1, 25), customer_due=D(2026, 3, 1)),
        link(pn="102", qty_needed=10.0, need_date=D(2026, 2, 20)),  # after the new date
    ]

    _, event = impact_event(ev(), links, [], CFG)

    assert event["proposal"] == "ask_partial"
    assert event["partial_qty"] == 50.0
    assert event["partial_by"] == D(2026, 1, 25)
    assert event["reason"] == (
        "2 needs before the new date; a partial delivery of 50 by 2026-01-25 would protect them."
    )
    assert event["customer_lines_hit"] == 1  # only pn 100 ships late


def test_ask_partial_needs_a_late_customer() -> None:
    links = [link(qty_needed=30.0, customer_due=D(2026, 3, 1))]

    _, event = impact_event(ev(), links, [], CFG)

    assert (event["proposal"], event["reason"]) == ("chase", CHASE_REASON)
    assert (event["partial_qty"], event["partial_by"]) == (30.0, D(2026, 1, 25))


def test_ask_partial_needs_a_partial_smaller_than_the_delayed_qty() -> None:
    links = [link(qty_needed=100.0), link(pn="101", cn="501", qty_needed=0.0)]

    _, event = impact_event(ev(), links, [], CFG)

    assert event["proposal"] == "chase_and_reconfirm_customers"
    assert event["reason"] == "2 customer lines would ship late."
    assert event["partial_qty"] == 100.0  # not < the delayed qty


def test_chase_when_production_is_hit_but_customers_hold() -> None:
    links = [
        link(customer_due=D(2026, 3, 1)),
        link(pn="101", customer_due=None),
        link(pn="102", customer_link_source="already_shipped"),
    ]

    _, event = impact_event(ev(qty_used=30.0), links, [], CFG)

    assert (event["proposal"], event["reason"]) == ("chase", CHASE_REASON)
    assert event["demands_hit"] == 3
    assert event["customer_lines_hit"] == 0
    assert event["customers_hit"] == 0
    assert event["worst_slack"] is None


def test_chase_and_reconfirm_counts_distinct_customer_lines_and_customers() -> None:
    links = [
        link(pn="100", cn="500", customer="2100101", qty_needed=30.0),
        link(pn="101", cn="500", customer="2100101", qty_needed=30.0),  # same customer line
        link(pn="102", cn="600", customer=None, qty_needed=30.0),  # late, customer unknown
    ]

    _, event = impact_event(ev(qty_used=90.0), links, [], CFG)

    assert event["proposal"] == "chase_and_reconfirm_customers"
    assert event["reason"] == "2 customer lines would ship late."
    assert event["customer_lines_hit"] == 2
    assert event["customers_hit"] == 1
    assert event["prod_orders_hit"] == 3


# ---- priority ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("need_date", "max_delay", "expected"),
    [
        pytest.param(D(2026, 1, 25), 16, 5.667, id="urg_days = 15: 5 * 17 / 15"),
        pytest.param(AS_OF, 21, 110.0, id="need on as_of clamps urg_days to 1"),
        pytest.param(D(2026, 1, 5), 21, 110.0, id="need before as_of clamps urg_days to 1"),
    ],
)
def test_priority_formula(need_date: date, max_delay: int, expected: float) -> None:
    links = [link(**o, need_date=need_date) for o in fan_out_overrides()]

    _, event = impact_event(ev(), links, [], CFG)

    assert event["customer_lines_hit"] == 4
    assert event["max_delay_days"] == max_delay
    assert event["priority"] == expected


def fan_out_overrides() -> list[Row]:
    return [
        {"pn": "100", "cn": "500", "customer": "2100101", "qty_needed": 25.0},
        {"pn": "100", "cn": "501", "customer": "2100101", "qty_needed": 25.0},
        {"pn": "101", "cn": "502", "customer": "2100102", "qty_needed": 25.0},
        {"pn": "102", "cn": "503", "customer": "2100103", "qty_needed": 25.0},
    ]


def test_priority_uses_the_earliest_hit_need_and_the_max_delay() -> None:
    links = [
        link(pn="100", need_date=D(2026, 1, 15), qty_needed=50.0),  # delay 21, urgency 5 d
        link(pn="101", cn="501", need_date=D(2026, 2, 1), qty_needed=50.0),  # delay 9
    ]

    _, event = impact_event(ev(), links, [], CFG)

    assert event["max_delay_days"] == 21
    assert event["customer_lines_hit"] == 2
    assert event["priority"] == round((1 + 2) * (1 + 21) / 5, 3)  # 13.2


def test_priority_without_a_hit_divides_by_999() -> None:
    _, event = impact_event(ev(), [link(need_date=D(2026, 3, 1))], [], CFG)

    assert event["priority"] == round(1 / 999, 3)


# ---- tie-break of 2 Nov (agreed with silver for parity) ----------------------------------------


def _tied_links() -> list[Row]:
    """Three demands on the same need date, given in reverse order of the agreed key; the
    third has no customer line (null `ca`, sorts last)."""
    return [
        link(pn="300", ca=None, cn=None, cr=None, customer=None, customer_due=None),
        link(pn="200"),
        link(pn="100"),
    ]


def test_tied_need_dates_allocate_in_the_agreed_order() -> None:
    """With 10 arriving at NEW and 20 later, only the first demand of the order
    (need_date, level, pa, ps, pn, pr, ca, cn, cr) is covered at NEW, whatever the input order."""
    later = NEW + timedelta(days=30)
    out_links, _ = impact_event(ev(qty_used=10.0, po_qty=10.0), _tied_links(), [(later, 20.0)], CFG)
    cover = {r["pn"]: r["cover_new"] for r in out_links}
    assert cover == {"100": NEW, "200": later, "300": later}
    reversed_links, _ = impact_event(
        ev(qty_used=10.0, po_qty=10.0), list(reversed(_tied_links())), [(later, 20.0)], CFG
    )
    assert {r["pn"]: r["cover_new"] for r in reversed_links} == cover


def test_demand_order_puts_nulls_last_and_follows_the_key() -> None:
    rows = sorted(_tied_links(), key=demand_order)
    assert [r["pn"] for r in rows] == ["100", "200", "300"]
    assert DEMAND_ORDER == ("need_date", "level", "pa", "ps", "pn", "pr", "ca", "cn", "cr")


def test_supplies_are_ordered_by_date_then_qty() -> None:
    supplies = [(NEW, 5.0), (ORIGINAL, 2.0), (NEW, 1.0), (ORIGINAL, 1.0)]
    demands = [(k, ORIGINAL, 1.0) for k in range(9)]
    covers = [allocate(demands, s) for s in (supplies, list(reversed(supplies)))]
    assert covers[0] == covers[1]
    assert [covers[0][k] for k in range(9)] == [ORIGINAL] * 3 + [NEW] * 6
