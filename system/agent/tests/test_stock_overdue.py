"""Overdue open demand takes the stock first (#1, R9): `s05.stock.overdue_demand` and its place in
`stock_readings`. One event on one item; each case is one production order needing the item.
Invented codes only."""

from dataclasses import dataclass, replace
from datetime import date, timedelta

import duckdb
import pyarrow as pa
import pytest

from steps.pipeline.impact_event import _split_past_due, impact_event
from steps.s05_stock_and_other_supply import stock as stock_step
from steps.s05_stock_and_other_supply.stock import overdue_demand, stock_readings
from steps.s06_production_orders.demand import _level_one, _po_head
from steps.shared.contract import schema as cs
from steps.shared.engine.schema import EngineConfig
from tests.test_reference_impact import ev, link

AS_OF = date(2025, 6, 10)
DAY = timedelta(days=1)
ITEM, OTHER_ITEM = "CP0001AA", "CP0002BB"
ON = EngineConfig(stock_mode="on")
LOOKBACK = ON.lookback_days  # the engine's window starts at as_of - 7
EDGE = AS_OF - LOOKBACK * DAY  # the first need date still inside the window
TABLES = ("po_lines", "production_orders", "production_components", cs.STOCK_PROJECTION.name)
DELAYED = ("2025", "", "1000", "1")


@dataclass(frozen=True)
class Order:
    """One production order with one component line of `qty` of the item."""

    need: date  # planned completion - 1
    qty: float = 10.0
    component: str = ITEM
    d_order: date = AS_OF - 60 * DAY
    d_completed: date | None = None
    d_issued: date | None = None


def _con(orders: tuple[Order, ...], on_hand: float | None = 40.0) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE production_orders (a VARCHAR, s VARCHAR, n VARCHAR, r VARCHAR,"
        " item VARCHAR, order_code VARCHAR, d_order DATE, d_plan_start DATE, d_original DATE,"
        " d_completed DATE, subcontracted BOOLEAN, qty DOUBLE)"
    )
    con.execute(
        "CREATE TABLE production_components (a VARCHAR, s VARCHAR, n VARCHAR, component VARCHAR,"
        " qty_required DOUBLE, d_needed DATE, d_first_issue DATE, d_issued DATE)"
    )
    for k, o in enumerate(orders):
        key = ("2025", "", str(500 + k))
        con.execute(
            "INSERT INTO production_orders VALUES (?,?,?,'1','FG01',NULL,?,?,?,?,false,1)",
            [*key, o.d_order, o.need - 5 * DAY, o.need + DAY, o.d_completed],
        )
        con.execute(
            "INSERT INTO production_components VALUES (?,?,?,?,?,?,NULL,?)",
            [*key, o.component, o.qty, o.need, o.d_issued],
        )
    con.execute(
        "CREATE TABLE po_lines (a VARCHAR, s VARCHAR, n VARCHAR, r VARCHAR, item VARCHAR,"
        " warehouse VARCHAR, d_order DATE, d_first_receipt DATE, d_received DATE, qty DOUBLE)"
    )
    con.execute(
        "INSERT INTO po_lines VALUES (?,?,?,?,?,'1',?,NULL,NULL,100)", [*DELAYED, ITEM, EDGE]
    )
    con.execute(
        "CREATE TABLE stock_projection (snapshot_on DATE, item VARCHAR, warehouse VARCHAR,"
        " day DATE, on_hand DOUBLE, safety_stock DOUBLE)"
    )
    if on_hand is not None:
        con.execute(
            "INSERT INTO stock_projection VALUES (?,?,'1',?,?,NULL)",
            [AS_OF - DAY, ITEM, AS_OF - DAY, on_hand],
        )
    else:  # another item's row: the table is fresh, this item has no row
        con.execute(
            "INSERT INTO stock_projection VALUES (?,?,'1',?,5,NULL)",
            [AS_OF - DAY, OTHER_ITEM, AS_OF - DAY],
        )
    return con


def _events() -> pa.Table:
    a, s, n, r = DELAYED
    return pa.table(
        {
            "event_id": pa.array([7], pa.int64()),
            "as_of": pa.array([AS_OF], pa.date32()),
            "item": [f" {ITEM.lower()} "],  # codes are compared with upper(trim())
            "a": [a],
            "s": [s],
            "n": [n],
            "r": [r],
        }
    )


def _overdue(*orders: Order, cfg: EngineConfig = ON) -> float:
    con = _con(orders)
    try:
        rows = overdue_demand(con, _events(), cfg).to_pylist()
    finally:
        con.close()
    return float(rows[0]["qty"]) if rows else 0.0


OLD = EDGE - DAY  # the latest overdue need date

CASES = {
    "needed the day before the window: overdue": ((Order(OLD),), 10.0),
    "needed 180 days ago: overdue, on the age limit": ((Order(AS_OF - 180 * DAY),), 10.0),
    "needed 181 days ago: past the age limit, dead demand": ((Order(AS_OF - 181 * DAY),), 0.0),
    "needed on the first day of the window: the engine's demand, not overdue": (
        (Order(EDGE),),
        0.0,
    ),
    "needed after as_of: not overdue": ((Order(AS_OF + 20 * DAY),), 0.0),
    "several overdue orders add up": ((Order(OLD, 10.0), Order(OLD - 30 * DAY, 2.5)), 12.5),
    "overdue and in-window orders: only the overdue ones": (
        (Order(OLD, 10.0), Order(EDGE, 99.0), Order(AS_OF + DAY, 99.0)),
        10.0,
    ),
    "issued by as_of: no longer open": ((Order(OLD, d_issued=AS_OF),), 0.0),
    "issued after as_of: still open on the day": ((Order(OLD, d_issued=AS_OF + DAY),), 10.0),
    "order completed by as_of: not open": ((Order(OLD, d_completed=AS_OF),), 0.0),
    "order completed after as_of: open on the day": (
        (Order(OLD, d_completed=AS_OF + DAY),),
        10.0,
    ),
    "order created after as_of: not known yet": ((Order(OLD, d_order=AS_OF + DAY),), 0.0),
    "another item's overdue demand does not count": ((Order(OLD, component=OTHER_ITEM),), 0.0),
    "no production order at all": ((), 0.0),
}


@pytest.mark.parametrize(("orders", "expected"), CASES.values(), ids=CASES.keys())
def test_overdue_demand(orders: tuple[Order, ...], expected: float) -> None:
    assert _overdue(*orders) == expected


def test_the_age_limit_is_a_setting() -> None:
    """STOCK_OVERDUE_MAX_DAYS (27 Nov 2026): None = no limit, the rule before."""
    old = Order(AS_OF - 400 * DAY)
    assert _overdue(old) == 0.0
    assert _overdue(old, cfg=replace(ON, stock_overdue_max_days=None)) == 10.0
    assert _overdue(old, cfg=replace(ON, stock_overdue_max_days=400)) == 10.0


def test_the_window_bound_comes_from_the_config() -> None:
    order = Order(AS_OF - 3 * DAY)
    assert _overdue(order) == 0.0
    assert _overdue(order, cfg=replace(ON, lookback_days=2)) == 10.0


PAST_DUE_CASES = {
    # (past_due_demand, need date, overdue qty): with `separate` / `exclude` the demands needed
    # in [as_of - 7, as_of) leave the allocation, so they take the stock first (29 Nov 2026)
    "include, inside the window: the allocation's demand": ("include", EDGE, 0.0),
    "include, the day before as_of: the allocation's demand": ("include", AS_OF - DAY, 0.0),
    "separate, inside the window, before as_of: overdue": ("separate", EDGE, 10.0),
    "separate, the day before as_of: overdue": ("separate", AS_OF - DAY, 10.0),
    "separate, on as_of: judged by the allocation": ("separate", AS_OF, 0.0),
    "exclude, the day before as_of: overdue": ("exclude", AS_OF - DAY, 10.0),
    "separate, before the window: overdue as before": ("separate", OLD, 10.0),
    "separate, past the age limit: dead demand": ("separate", AS_OF - 181 * DAY, 0.0),
}


@pytest.mark.parametrize(
    ("mode", "need", "expected"), PAST_DUE_CASES.values(), ids=PAST_DUE_CASES.keys()
)
def test_past_due_demand_out_of_the_allocation_takes_the_stock_first(
    mode: str, need: date, expected: float
) -> None:
    cfg = replace(ON, past_due_demand=mode)  # type: ignore[arg-type]
    assert _overdue(Order(need), cfg=cfg) == expected


@pytest.mark.parametrize("mode", ["include", "separate", "exclude"])
def test_overdue_and_judged_demand_never_count_a_line_twice(mode: str) -> None:
    """Every open line needed up to the horizon is either netted from the stock (overdue) or
    judged by the allocation, never both: `include` judges [as_of - 7, ...], `separate` /
    `exclude` judge [as_of, ...] (the rest of the window is already short)."""
    cfg = replace(ON, past_due_demand=mode)  # type: ignore[arg-type]
    orders = tuple(Order(AS_OF + k * DAY, qty=11.0 + k) for k in range(-10, 4))
    con = _con(orders)
    try:
        overdue = overdue_demand(con, _events_with_email(), cfg).to_pylist()[0]["qty"]
        _po_head(con)
        _level_one(con, cfg)
        dem1 = con.execute(
            "SELECT 1, 'as_built', need_date, qty_needed, NULL::DATE FROM dem1"
        ).fetchall()
    finally:
        con.close()
    names = ("level", "demand_source", "need_date", "qty_needed", "d_plan_end")
    rows = [dict(zip(names, r, strict=True)) for r in dem1]
    judged, _ = _split_past_due(rows, AS_OF, cfg)
    first_judged = EDGE if mode == "include" else AS_OF
    judged_qty = sum(r["qty_needed"] for r in judged)
    assert judged_qty == sum(o.qty for o in orders if o.need >= first_judged)
    assert overdue + judged_qty == sum(o.qty for o in orders)


def _events_with_email() -> pa.Table:
    return _events().append_column("email_id", pa.array(["m1"]))


def test_overdue_and_level_one_demand_never_count_a_line_twice() -> None:
    """The same open lines, split at the window's first day: every open line needed up to the
    horizon is in exactly one of the two."""
    orders = tuple(Order(EDGE + k * DAY, qty=5.0 + k) for k in range(-4, 5))
    con = _con(orders)
    try:
        a, s, n, r = DELAYED
        events = pa.table(
            {
                "event_id": pa.array([7], pa.int64()),
                "email_id": ["m1"],
                "as_of": pa.array([AS_OF], pa.date32()),
                "item": [ITEM],
                "a": [a], "s": [s], "n": [n], "r": [r],
            }
        )  # fmt: skip
        overdue = overdue_demand(con, events, ON).to_pylist()[0]["qty"]
        con.register("events", events)
        _po_head(con)
        _level_one(con, ON)
        level_one = con.execute("SELECT sum(qty_needed), count(*) FROM dem1").fetchall()[0]
    finally:
        con.close()
    assert overdue == sum(o.qty for o in orders if o.need < EDGE)
    assert level_one == (sum(o.qty for o in orders if o.need >= EDGE), 5)
    assert overdue + level_one[0] == sum(o.qty for o in orders)


# ---- in the reading -----------------------------------------------------------------------------
def _reading(
    *orders: Order, on_hand: float | None = 40.0, cfg: EngineConfig = ON
) -> stock_step.StockReading:
    con = _con(orders, on_hand)
    try:
        return stock_readings(con, _events(), cfg, TABLES)[7]
    finally:
        con.close()


@pytest.mark.parametrize(
    ("on_hand", "overdue_qty", "usable"),
    [
        (40.0, 15.0, 25.0),
        (40.0, 40.0, 0.0),
        (40.0, 90.0, 0.0),
        (-5.0, 15.0, 0.0),
        (40.0, 0.0, 40.0),
    ],
)
def test_overdue_takes_the_stock_first_never_below_zero(
    on_hand: float, overdue_qty: float, usable: float
) -> None:
    orders = (Order(OLD, overdue_qty),) if overdue_qty else ()
    reading = _reading(*orders, on_hand=on_hand)

    assert (reading.on_hand, reading.overdue, reading.usable) == (on_hand, overdue_qty, usable)


def test_the_switch_off_gives_the_plain_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = _reading(on_hand=40.0)
    with_overdue = _reading(Order(OLD, 15.0))
    assert (with_overdue.usable, plain.usable) == (25.0, 40.0)

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("the overdue query ran with stock_overdue off")

    monkeypatch.setattr(stock_step, "overdue_demand", boom)
    assert _reading(Order(OLD, 15.0), cfg=replace(ON, stock_overdue=False)) == plain


def test_an_unknown_reading_asks_for_no_overdue_demand(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("the overdue query ran for an unknown stock")

    monkeypatch.setattr(stock_step, "overdue_demand", boom)
    reading = _reading(Order(OLD, 15.0), on_hand=None)

    assert (reading.note, reading.overdue, reading.usable) == ("unknown_no_row", 0.0, None)


@pytest.mark.parametrize(
    ("mode", "overdue", "usable"),
    [("include", 0.0, 30.0), ("separate", 20.0, 10.0), ("exclude", 20.0, 10.0)],
)
def test_a_demand_already_short_in_the_window_takes_the_stock_in_the_reading(
    mode: str, overdue: float, usable: float
) -> None:
    """Needed 2 days before as_of: with `include` the allocation serves it from the stock; with
    `separate` / `exclude` it is out of the allocation, so the reading nets it first."""
    cfg = replace(ON, past_due_demand=mode)  # type: ignore[arg-type]
    reading = _reading(Order(AS_OF - 2 * DAY, 20.0), on_hand=30.0, cfg=cfg)
    assert (reading.overdue, reading.usable) == (overdue, usable)


def test_through_the_engine_the_later_demands_are_hit_again() -> None:
    """Stock 30 would cover the three demands; 20 of it is owed to overdue orders, so only the
    first one is covered."""
    links = [link(pn=p, need_date=date(2026, 1, d)) for p, d in (("A", 22), ("B", 25), ("C", 28))]
    reading = replace(_reading(Order(OLD, 20.0), on_hand=30.0), day=None)

    _, plain = impact_event(ev(), links, [], ON, stock=replace(reading, overdue=0.0))
    _, event = impact_event(ev(), links, [], ON, stock=reading)

    assert (plain["demands_hit"], plain["proposal"]) == (0, "accept")
    assert (event["demands_hit"], event["stock_qty"], event["stock_overdue_qty"]) == (2, 10.0, 20.0)
