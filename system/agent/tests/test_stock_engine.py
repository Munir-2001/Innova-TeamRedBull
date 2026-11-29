"""Stock in the per-event impact (#1): the usable stock is one more arrival on the as_of day, in
the run with the delay and in the baseline. Hand-built rows, as `test_reference_impact`."""

import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from steps.pipeline.impact_event import impact_event
from steps.s04_new_date.arrival import Arrival, reslip
from steps.s05_stock_and_other_supply.stock import StockReading, kept_supply
from steps.s09_proposal.proposal import (
    ACCEPT_REASON,
    ACCEPT_STOCK_REASON,
    NO_DEMAND_REASON,
    stock_columns,
)
from steps.s09_proposal.urgency import urgency
from steps.shared.engine.schema import IMPACT_EVENT_COLUMNS, STOCK_EVENT_COLUMNS, EngineConfig
from tests.test_reference_impact import AS_OF, NEW, ORIGINAL, SUPPLIER, by_pn, ev, link

D = date
Row = dict[str, Any]
OFF = EngineConfig(stock_mode="off")
ON = EngineConfig(stock_mode="on")
BALANCE_DAY = AS_OF - timedelta(days=1)
NO_STOCK: Row = dict.fromkeys(STOCK_EVENT_COLUMNS)
SPLIT = {
    "split_status": "split",
    "qty_now": 40.0,
    "date_now": D(2026, 1, 25),
    "qty_later": 60.0,
    "date_later": D(2026, 2, 5),
}


def known(on_hand: float, overdue: float = 0.0) -> StockReading:
    return StockReading(on_hand, BALANCE_DAY, "negative" if on_hand < 0 else "ok", overdue)


UNKNOWN = StockReading(None, None, "unknown_no_row")


def _without_stock(event: Row) -> Row:
    return {k: v for k, v in event.items() if k not in STOCK_EVENT_COLUMNS}


def _urgency(event: Row) -> str:
    summary = SimpleNamespace(**{k: event[k] for k in ("demands", "demands_hit")})
    summary.customer_lines_hit = event["customer_lines_hit"]
    return urgency(SimpleNamespace(impact=SimpleNamespace(summary=summary), supplier=None))[0]


# ---- the columns --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("stock", "expected"),
    [
        (None, (None, None, None, None, None, None, None)),
        (UNKNOWN, (None, None, None, None, "unknown_no_row", None, None)),
        (known(40.0), (40.0, 40.0, 0.0, BALANCE_DAY, "ok", 0.0, None)),
        (known(0.0), (0.0, 0.0, 0.0, BALANCE_DAY, "ok", 0.0, None)),
        (known(-12.5), (0.0, -12.5, 0.0, BALANCE_DAY, "negative", 0.0, None)),
        (known(40.0, overdue=15.0), (25.0, 40.0, 15.0, BALANCE_DAY, "ok", 0.0, None)),
        (known(40.0, overdue=90.0), (0.0, 40.0, 90.0, BALANCE_DAY, "ok", 0.0, None)),
        (
            replace(known(40.0, overdue=15.0), overlap=20.0, basis="delayed_line_netted"),
            (5.0, 40.0, 15.0, BALANCE_DAY, "ok", 20.0, "delayed_line_netted"),
        ),
        (
            replace(known(40.0), basis="backfilled"),
            (40.0, 40.0, 0.0, BALANCE_DAY, "ok", 0.0, "backfilled"),
        ),
    ],
)
def test_stock_columns(stock: StockReading | None, expected: tuple[Any, ...]) -> None:
    assert tuple(stock_columns(stock).values()) == expected
    assert tuple(stock_columns(stock)) == STOCK_EVENT_COLUMNS
    # the stock columns, then the uncertainty flags (29 Nov 2026)
    assert tuple(c for c, _ in IMPACT_EVENT_COLUMNS)[-8:-1] == STOCK_EVENT_COLUMNS


@pytest.mark.parametrize("links", [[], [link()]], ids=["no demand", "one demand"])
def test_mode_off_ignores_a_reading_and_leaves_the_columns_null(links: list[Row]) -> None:
    plain = impact_event(ev(), links, [], OFF)
    given = impact_event(ev(), links, [], OFF, stock=known(1000.0))

    assert given == plain
    assert {k: plain[1][k] for k in STOCK_EVENT_COLUMNS} == NO_STOCK


def test_no_demand_row_carries_the_reading() -> None:
    _, event = impact_event(ev(), [], [], ON, stock=known(40.0, overdue=15.0))

    assert (event["proposal"], event["reason"]) == ("accept", NO_DEMAND_REASON)
    assert {k: event[k] for k in STOCK_EVENT_COLUMNS} == stock_columns(known(40.0, 15.0))


# ---- the table ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Case:
    links: list[Row]
    stock: StockReading | None
    delays: dict[str, int]  # per production order, with the stock
    proposal: str
    event: Row = field(default_factory=ev)
    other: list[Arrival] = field(default_factory=list)
    equal_to_off: bool = False
    reason: str | None = None


def three() -> list[Row]:
    return [
        link(pn="A", need_date=D(2026, 1, 22)),
        link(pn="B", need_date=D(2026, 1, 25)),
        link(pn="C", need_date=D(2026, 1, 28)),
    ]


CASES = {
    "stock unknown (no row): equal to off, with the note": Case(
        three(), UNKNOWN, {"A": 19, "B": 16, "C": 13}, "ask_partial", equal_to_off=True
    ),
    "no reading at all in mode on: equal to off": Case(
        three(), None, {"A": 19, "B": 16, "C": 13}, "ask_partial", equal_to_off=True
    ),
    "stock covers every demand: accept with the stock reason": Case(
        three(), known(30.0), {"A": 0, "B": 0, "C": 0}, "accept", reason=ACCEPT_STOCK_REASON
    ),
    "stock covers the first of three demands: the later ones are hit": Case(
        three(), known(10.0), {"A": 0, "B": 16, "C": 13}, "ask_partial"
    ),
    "stock 0 is known and equal to off": Case(
        three(), known(0.0), {"A": 19, "B": 16, "C": 13}, "ask_partial", equal_to_off=True
    ),
    "a negative balance counts as 0": Case(
        three(), known(-12.5), {"A": 19, "B": 16, "C": 13}, "ask_partial", equal_to_off=True
    ),
    "stock all taken by overdue demand: equal to off": Case(
        three(), known(30.0, overdue=30.0), {"A": 19, "B": 16, "C": 13}, "ask_partial",
        equal_to_off=True,
    ),
    "overdue demand takes the stock first: only the rest is given": Case(
        three(), known(30.0, overdue=20.0), {"A": 0, "B": 16, "C": 13}, "ask_partial"
    ),
    "common part: only the extra shortage is blamed, with stock too": Case(
        [
            link(pn="A", need_date=D(2026, 1, 5)),  # stock, on as_of: short in both runs
            link(pn="C", need_date=D(2026, 1, 25)),  # the other PO, in both runs
            link(pn="F", need_date=D(2026, 1, 27)),  # the delayed line: short only with the delay
            link(pn="B", need_date=D(2026, 3, 1)),  # uncovered in both runs
        ],
        known(10.0),
        {"A": 0, "C": 0, "F": 14, "B": 0},
        "chase_and_reconfirm_customers",
        event=ev(qty_used=10.0),
        other=[(D(2026, 1, 15), 10.0)],
    ),
    "a need before as_of covered by stock: short in both runs, delay 0": Case(
        [link(pn="A", need_date=D(2026, 1, 5))], known(10.0), {"A": 0}, "accept",
        reason=ACCEPT_STOCK_REASON,
    ),
    "partial split with stock: the first part covers the later need": Case(
        [
            link(pn="early", qty_needed=40.0, need_date=D(2026, 1, 25)),
            link(pn="late", qty_needed=40.0, need_date=D(2026, 1, 30)),
        ],
        known(40.0),
        {"early": 0, "late": 0},
        "accept",
        event=ev(**SPLIT),
        reason=ACCEPT_STOCK_REASON,
    ),
    "two POs for one item with stock: stock, then the other line": Case(
        [link(pn="A", qty_needed=50.0)], known(20.0), {"A": 0}, "accept",
        other=[(D(2026, 1, 22), 100.0)], reason=ACCEPT_STOCK_REASON,
    ),
    "other supply alone covers and the stock is 0: the stock-independent reason stays": Case(
        [link(pn="A", qty_needed=50.0)], known(0.0), {"A": 0}, "accept",
        other=[(D(2026, 1, 22), 100.0)], reason=ACCEPT_REASON, equal_to_off=True,
    ),
    "the reveal: uncovered in both runs without stock, hit with it": Case(
        [link(pn="A", qty_needed=15.0, need_date=D(2026, 1, 22))], known(5.0), {"A": 19},
        "chase_and_reconfirm_customers", event=ev(qty_used=10.0),
    ),
    "BOM demand is served by the stock like a production order": Case(
        [
            link(pn="A", need_date=D(2026, 1, 22)),
            link(level=3, demand_source="bom", pa=None, pn="bom", d_plan_end=None),
        ],
        known(10.0),
        {"A": 0, "bom": 16},
        "ask_partial",
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_stock_cases(case: Case) -> None:
    off_links, off_event = impact_event(case.event, case.links, case.other, OFF)
    out_links, event = impact_event(case.event, case.links, case.other, ON, stock=case.stock)

    assert {k: r["delay_days"] for k, r in by_pn(out_links).items()} == case.delays
    assert event["proposal"] == case.proposal
    assert {k: event[k] for k in STOCK_EVENT_COLUMNS} == stock_columns(case.stock)
    assert event["demands_hit"] == sum(d > 0 for d in case.delays.values())
    if case.reason is not None:
        assert event["reason"] == case.reason
    if case.equal_to_off:
        assert out_links == off_links
        assert _without_stock(event) == _without_stock(off_event)


def test_stock_covering_everything_is_low_urgency() -> None:
    _, off_event = impact_event(ev(), three(), [], OFF)
    _, event = impact_event(ev(), three(), [], ON, stock=known(30.0))

    assert (_urgency(off_event), _urgency(event)) == ("High", "Low")
    assert (event["customer_lines_hit"], event["short_qty"], event["partial_qty"]) == (0, 0.0, None)
    assert event["priority"] == 0.001  # the reference's no-hit priority, unchanged


def test_the_stock_arrives_on_as_of_in_both_runs() -> None:
    out_links, _ = impact_event(ev(), three(), [], ON, stock=known(10.0))

    rows = by_pn(out_links)
    assert (rows["A"]["cover_base"], rows["A"]["cover_new"]) == (AS_OF, AS_OF)
    assert (rows["B"]["cover_base"], rows["B"]["cover_new"]) == (ORIGINAL, NEW)


def test_the_reveal_is_not_hit_without_stock() -> None:
    case = CASES["the reveal: uncovered in both runs without stock, hit with it"]
    off_links, off_event = impact_event(case.event, case.links, [], OFF)

    assert (off_links[0]["cover_base"], off_links[0]["cover_new"]) == (None, None)
    assert off_event["demands_hit"] == 0


def test_ship_date_with_stock_still_pushes_the_cover_by_ship_days() -> None:
    links = [link(pn="A", qty_needed=5.0), link(pn="B")]
    arrival, _ = impact_event(ev(date_kind="arrival"), links, [], ON, stock=known(5.0))
    ship, _ = impact_event(ev(date_kind="ship"), links, [], ON, stock=known(5.0))

    assert by_pn(arrival)["A"]["delay_days"] == by_pn(ship)["A"]["delay_days"] == 0
    assert by_pn(ship)["B"]["cover_new"] == NEW + timedelta(days=ON.ship_days)
    assert by_pn(ship)["B"]["delay_days"] == by_pn(arrival)["B"]["delay_days"] + ON.ship_days


def test_risk_mode_with_stock_adds_the_reslip_announced_does_not() -> None:
    history = [(SUPPLIER, D(2025, m, 1), D(2025, m, 6)) for m in (6, 7, 8)]  # p80 = 5
    slip = reslip(history, SUPPLIER, AS_OF)
    links = [link(pn="A", qty_needed=5.0), link(pn="B")]

    announced, _ = impact_event(ev(), links, [], ON, slip, stock=known(5.0))
    risk, _ = impact_event(ev(), links, [], replace(ON, arrival="risk"), slip, stock=known(5.0))

    assert by_pn(risk)["A"]["delay_days"] == by_pn(announced)["A"]["delay_days"] == 0
    assert by_pn(risk)["B"]["delay_days"] == by_pn(announced)["B"]["delay_days"] + 5


def test_final_dates_are_not_read_with_stock() -> None:
    """The stock path reads the planned dates only: a moved final need date changes nothing."""
    planned = [link(pn="A", need_date_final=None), link(pn="B", need_date_final=None)]
    moved = [
        link(pn="A", need_date_final=D(2026, 6, 1)),
        link(pn="B", need_date_final=D(2025, 1, 1)),
    ]

    assert impact_event(ev(), moved, [], ON, stock=known(10.0)) == impact_event(
        ev(), planned, [], ON, stock=known(10.0)
    )


def test_inputs_are_left_alone_and_the_run_is_deterministic() -> None:
    stock = known(10.0, overdue=3.0)
    first = impact_event(ev(), three(), [], ON, stock=stock)

    assert impact_event(ev(), three(), [], ON, stock=stock) == first
    assert stock == known(10.0, overdue=3.0)


# ---- properties ---------------------------------------------------------------------------------
FAR = date.max  # an uncovered demand is later than any cover


def _random_world(rng: random.Random) -> tuple[Row, list[Row], list[Arrival]]:
    links = [
        link(
            pn=f"P{k}",
            qty_needed=float(rng.randint(0, 40)),
            need_date=AS_OF + timedelta(days=rng.randint(-7, 90)),
        )
        for k in range(rng.randint(1, 8))
    ]
    other = [
        (AS_OF + timedelta(days=rng.randint(-20, 90)), float(rng.randint(1, 60)))
        for _ in range(rng.randint(0, 3))
    ]
    event = ev(
        qty_used=float(rng.randint(1, 120)), new_date=ORIGINAL + timedelta(days=rng.randint(1, 60))
    )
    return event, links, other


def _covers(out_links: list[Row]) -> dict[str, tuple[date, date]]:
    return {r["pn"]: (r["cover_base"] or FAR, r["cover_new"] or FAR) for r in out_links}


@pytest.mark.parametrize("seed", range(200))
def test_stock_never_makes_a_cover_later_and_enough_stock_clears_the_event(seed: int) -> None:
    rng = random.Random(seed)
    event, links, other = _random_world(rng)
    amount = float(rng.randint(0, 150))
    without = _covers(impact_event(event, links, other, OFF)[0])

    out_links, _ = impact_event(event, links, other, ON, stock=known(amount))

    for pn, (base, new) in _covers(out_links).items():
        assert base <= without[pn][0] and new <= without[pn][1]
        assert base <= new  # the baseline is never worse than the run with the delay
    # `demands_hit` is NOT asserted to fall: stock can reveal a hit (see the reveal case)
    total = sum(r["qty_needed"] for r in links)
    _, cleared = impact_event(event, links, other, ON, stock=known(total))
    assert cleared["demands_hit"] == 0 and cleared["proposal"] == "accept"


# ---- partly received lines (STOCK_OVERLAP=net, 27 Nov 2026) --------------------------------------
OTHER_ROWS = [
    {"event_id": 1, "arr": D(2026, 1, 20), "qty": 50.0, "partly_received": True},
    {"event_id": 1, "arr": D(2026, 1, 21), "qty": 30.0, "partly_received": False},
]


@pytest.mark.parametrize(
    ("reading", "kept"),
    [
        (None, [50.0, 30.0]),  # STOCK_MODE=off: no reading, nothing dropped
        (UNKNOWN, [50.0, 30.0]),  # stock unknown: nothing can be counted twice
        (known(40.0), [50.0, 30.0]),
        (replace(known(40.0), drop_partly_received=True), [30.0]),
    ],
)
def test_another_partly_received_line_leaves_the_supply_only_with_known_stock(
    reading: StockReading | None, kept: list[float]
) -> None:
    assert [r["qty"] for r in kept_supply(OTHER_ROWS, reading)] == kept


def test_the_partly_received_delayed_line_comes_out_of_the_stock() -> None:
    """40 on hand, the delayed line (30 ordered) partly received: only 10 is given to the
    demands; the delayed quantity still arrives on the new date."""
    netted = replace(known(40.0), overlap=30.0, basis="delayed_line_netted")
    _, event = impact_event(ev(), three(), [], ON, stock=netted)
    _, plain = impact_event(ev(), three(), [], ON, stock=known(10.0))

    assert (event["stock_qty"], event["stock_overlap_qty"]) == (10.0, 30.0)
    assert event["stock_basis"] == "delayed_line_netted"
    assert _without_stock(event) == _without_stock(plain)
