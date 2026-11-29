"""`s05.stock.stock_supply` (#1): the stock reading of an event, or why it is unknown.

One event on a delayed PO line; each case sets the stock rows and the PO lines and gives the
expected (on_hand, day, note), and with `extra` the (overlap, drop_partly_received, basis).
The rules before 27 Nov 2026 run with `BEFORE_27_NOV` (overlap unknown, the event's item);
the defaults (overlap net, the PO line's item, backfill on) with `ON`. Invented codes only."""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

import duckdb
import pyarrow as pa
import pytest

from steps.s05_stock_and_other_supply.stock import (
    STOCK_NOTES,
    StockReading,
    parse_warehouses,
    readings,
    stock_supply,
)
from steps.shared.contract import schema as cs
from steps.shared.engine.schema import EngineConfig

D = date
AS_OF = D(2025, 6, 10)
DAY = timedelta(days=1)
ITEM, OTHER_ITEM = "CP0001AA", "CP0002BB"
MAIN, SUB, DEPOT = "1", "T001", "D9"
DELAYED = ("2025", "", "1000", "1")
OTHER = ("2025", "", "2000", "1")
ON = EngineConfig(stock_mode="on")
BEFORE_27_NOV = replace(ON, stock_overlap="unknown", stock_item="event")
LINE_QTY = 30.0
TABLES = ("po_lines", cs.STOCK_PROJECTION.name)

Stock = tuple[date, str, str, date, float]  # snapshot_on, item, warehouse, day, on_hand
Unknown = (None, None)


def _row(day: date, on_hand: float, item: str = ITEM, warehouse: str = MAIN) -> Stock:
    return (day, item, warehouse, day, on_hand)


@dataclass(frozen=True)
class Line:
    key: tuple[str, str, str, str] = DELAYED
    item: str = ITEM
    warehouse: str = MAIN
    d_order: date = AS_OF - 30 * DAY
    d_first_receipt: date | None = None
    d_received: date | None = None
    qty: float = LINE_QTY
    qty_received: float | None = None
    closed_flag: str | None = None


@dataclass(frozen=True)
class Case:
    stock: tuple[Stock, ...]
    expected: tuple[float | None, date | None, str]
    lines: tuple[Line, ...] = (Line(),)
    event_item: str = ITEM
    as_of: date = AS_OF
    cfg: EngineConfig = BEFORE_27_NOV
    tables: tuple[str, ...] = field(default=TABLES)
    extra: tuple[float | None, bool, str | None] | None = None  # overlap, drop, basis
    sources: tuple[str | None, ...] | None = None  # `source` per stock row; None = no column
    qty_used: float | None = None  # the event's delayed quantity


def _con(case: Case) -> tuple[duckdb.DuckDBPyConnection, pa.Table]:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE po_lines (a VARCHAR, s VARCHAR, n VARCHAR, r VARCHAR, item VARCHAR,"
        " warehouse VARCHAR, d_order DATE, d_first_receipt DATE, d_received DATE, qty DOUBLE,"
        " qty_received DOUBLE, closed_flag VARCHAR)"
    )
    con.executemany(
        "INSERT INTO po_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                *ln.key,
                ln.item,
                ln.warehouse,
                ln.d_order,
                ln.d_first_receipt,
                ln.d_received,
                ln.qty,
                ln.qty_received,
                ln.closed_flag,
            )  # fmt: skip
            for ln in case.lines
        ],
    )
    if cs.STOCK_PROJECTION.name in case.tables:
        source = ", source VARCHAR" if case.sources is not None else ""
        con.execute(
            "CREATE TABLE stock_projection (snapshot_on DATE, item VARCHAR, warehouse VARCHAR,"
            f" day DATE, on_hand DOUBLE, safety_stock DOUBLE{source})"
        )
        if case.stock and case.sources is not None:
            con.executemany(
                "INSERT INTO stock_projection VALUES (?,?,?,?,?,NULL,?)",
                [(*row, src) for row, src in zip(case.stock, case.sources, strict=True)],
            )
        elif case.stock:
            con.executemany(
                "INSERT INTO stock_projection VALUES (?,?,?,?,?,NULL)", list(case.stock)
            )
    a, s, n, r = DELAYED
    events = pa.table(
        {
            "event_id": pa.array([7], pa.int64()),
            "as_of": pa.array([case.as_of], pa.date32()),
            "item": [case.event_item],
            "a": [a],
            "s": [s],
            "n": [n],
            "r": [r],
            "qty_used": pa.array([case.qty_used], pa.float64()),
        }
    )
    return con, events


def _read(case: Case) -> StockReading:
    con, events = _con(case)
    try:
        return readings(stock_supply(con, events, case.cfg, case.tables))[7]
    finally:
        con.close()


BEFORE, AFTER = AS_OF - 2 * DAY, AS_OF + 5 * DAY  # BEFORE is inside the max age
PARTLY = {"d_first_receipt": BEFORE, "d_received": AFTER}

CASES = {
    "row before as_of": Case((_row(BEFORE, 40.0),), (40.0, BEFORE, "ok")),
    "row on as_of: the end-of-day balance is known": Case(
        (_row(BEFORE, 40.0), _row(AS_OF, 25.0)), (25.0, AS_OF, "ok")
    ),
    "row after as_of is not read": Case(
        (_row(BEFORE, 40.0), _row(AS_OF + DAY, 999.0)), (40.0, BEFORE, "ok")
    ),
    "poisoned rows after as_of (snapshot_on and day) never change the answer": Case(
        (
            _row(BEFORE, 40.0),
            (AS_OF + DAY, ITEM, MAIN, AS_OF - DAY, 999.0),  # taken later, about an earlier day
            (AS_OF + DAY, ITEM, MAIN, AS_OF + DAY, 999.0),
            (BEFORE, ITEM, MAIN, AS_OF + DAY, 999.0),  # a projection past as_of
        ),
        (40.0, BEFORE, "ok"),
    ),
    "the latest snapshot on or before as_of wins, then its latest day": Case(
        (
            (BEFORE - DAY, ITEM, MAIN, AS_OF, 111.0),  # an older snapshot's projection
            (BEFORE, ITEM, MAIN, BEFORE, 40.0),
            (BEFORE, ITEM, MAIN, AS_OF - DAY, 35.0),
        ),
        (35.0, AS_OF - DAY, "ok"),
    ),
    "only rows after as_of for the pair": Case(
        (_row(BEFORE, 5.0, item=OTHER_ITEM), _row(AFTER, 40.0)), (*Unknown, "unknown_no_row")
    ),
    "as_of before the first row of the table": Case(
        (_row(AS_OF + DAY, 40.0),), (*Unknown, "unknown_before_anchor")
    ),
    "as_of on the last day + max age": Case(
        (_row(AS_OF - 3 * DAY, 40.0),), (40.0, AS_OF - 3 * DAY, "ok")
    ),
    "as_of past the last day + max age (calendar days)": Case(
        (_row(AS_OF - 4 * DAY, 40.0),),
        (*Unknown, "unknown_stale"),
        cfg=replace(BEFORE_27_NOV, stock_max_age_basis="calendar"),
    ),
    # working days (default): AS_OF is a Tuesday; Friday's balance holds until Wednesday
    "working days: Friday's balance on the Monday after": Case(
        (_row(D(2025, 6, 6), 40.0),), (40.0, D(2025, 6, 6), "ok"), as_of=D(2025, 6, 9), cfg=ON
    ),
    "working days: Friday's balance on the Wednesday after (3 working days)": Case(
        (_row(D(2025, 6, 6), 40.0),), (40.0, D(2025, 6, 6), "ok"), as_of=D(2025, 6, 11), cfg=ON
    ),
    "working days: Friday's balance is stale on the Thursday after": Case(
        (_row(D(2025, 6, 6), 40.0),), (*Unknown, "unknown_stale"), as_of=D(2025, 6, 12), cfg=ON
    ),
    "working days: Christmas and St Stephen do not count (23 Dec -> 30 Dec ok)": Case(
        (_row(D(2025, 12, 23), 40.0),),
        (40.0, D(2025, 12, 23), "ok"),
        as_of=D(2025, 12, 30),
        lines=(Line(d_order=D(2025, 11, 1)),),
        cfg=ON,
    ),
    "working days: after the holiday bridge the balance does get stale (23 Dec -> 31 Dec)": Case(
        (_row(D(2025, 12, 23), 40.0),),
        (*Unknown, "unknown_stale"),
        as_of=D(2025, 12, 31),
        lines=(Line(d_order=D(2025, 11, 1)),),
        cfg=ON,
    ),
    "calendar days: the same Monday-after-Friday gap of 3 days is fine, 4 is stale": Case(
        (_row(D(2025, 6, 6), 40.0),),
        (*Unknown, "unknown_stale"),
        as_of=D(2025, 6, 10),
        cfg=replace(ON, stock_max_age_basis="calendar"),
    ),
    "the max age is a setting": Case(
        (_row(AS_OF - 4 * DAY, 40.0),),
        (40.0, AS_OF - 4 * DAY, "ok"),
        cfg=replace(ON, stock_max_age_days=4),
    ),
    "two warehouses with different last days: the line's warehouse, age from the table": Case(
        (_row(AS_OF - 20 * DAY, 40.0), _row(AS_OF - DAY, 7.0, warehouse=SUB)),
        (40.0, AS_OF - 20 * DAY, "ok"),
    ),
    "a line delivered to the subcontractor reads that warehouse": Case(
        (_row(BEFORE, 40.0), _row(BEFORE, 7.0, warehouse=SUB)),
        (7.0, BEFORE, "ok"),
        lines=(Line(warehouse=SUB),),
    ),
    "the line's warehouse is not in the table": Case(
        (_row(BEFORE, 40.0),), (*Unknown, "unknown_other_warehouse"), lines=(Line(warehouse=DEPOT),)
    ),
    "the event item (email) is not the PO line's item": Case(
        (_row(BEFORE, 40.0), _row(BEFORE, 9.0, item=OTHER_ITEM)),
        (*Unknown, "unknown_item_mismatch"),
        event_item=OTHER_ITEM,
    ),
    "no PO line for the event": Case(
        (_row(BEFORE, 40.0),), (*Unknown, "unknown_item_mismatch"), lines=(Line(key=OTHER),)
    ),
    "the delayed line is partly received at as_of": Case(
        (_row(BEFORE, 40.0),), (*Unknown, "unknown_overlap"), lines=(Line(**PARTLY),)
    ),
    "another open line of the item is partly received at as_of": Case(
        (_row(BEFORE, 40.0),),
        (*Unknown, "unknown_overlap"),
        lines=(Line(), Line(key=OTHER, **PARTLY)),
    ),
    "a first receipt with no last receipt yet is an overlap too": Case(
        (_row(BEFORE, 40.0),),
        (*Unknown, "unknown_overlap"),
        lines=(Line(), Line(key=OTHER, d_first_receipt=AS_OF)),
    ),
    "another line fully received by as_of is no overlap": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(), Line(key=OTHER, d_first_receipt=BEFORE - DAY, d_received=BEFORE)),
    ),
    "another line first received after as_of is no overlap": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(), Line(key=OTHER, d_first_receipt=AFTER, d_received=AFTER)),
    ),
    "a partly received line of another item, or ordered after as_of, is no overlap": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(
            Line(),
            Line(key=OTHER, item=OTHER_ITEM, **PARTLY),
            Line(key=("2025", "", "3000", "1"), d_order=AFTER, **PARTLY),
        ),
    ),
    "no stock table in the package": Case((), (*Unknown, "unknown_no_table"), tables=("po_lines",)),
    "an empty stock table": Case((), (*Unknown, "unknown_no_table")),
    "the item is not in the table": Case(
        (_row(BEFORE, 9.0, item=OTHER_ITEM),), (*Unknown, "unknown_no_row")
    ),
    "codes with spaces and lower case": Case(
        ((BEFORE, " cp0001aa ", " t001 ", BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(item="cp0001aa  ", warehouse="T001  "),),
        event_item=" CP0001aa",
    ),
    "a negative balance is returned as read": Case(
        (_row(BEFORE, -12.5),), (-12.5, BEFORE, "negative")
    ),
    "a zero balance is known": Case((_row(BEFORE, 0.0),), (0.0, BEFORE, "ok")),
    # ---- the defaults since 27 Nov 2026 (`ON`): stock known whenever it honestly can be
    "net: a known reading carries no overlap and no basis": Case(
        (_row(BEFORE, 40.0),), (40.0, BEFORE, "ok"), cfg=ON, extra=(0.0, False, None)
    ),
    "net: the delayed line partly received takes its quantity out of the stock": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(**PARTLY),),
        cfg=ON,
        extra=(LINE_QTY, False, "delayed_line_netted"),
    ),
    "net: another open line partly received leaves the other supply": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(), Line(key=OTHER, **PARTLY)),
        cfg=ON,
        extra=(0.0, True, "other_lines_dropped"),
    ),
    "net: both at once": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(**PARTLY), Line(key=OTHER, d_first_receipt=AS_OF)),
        cfg=ON,
        extra=(LINE_QTY, True, "delayed_line_netted,other_lines_dropped"),
    ),
    "net: a negative balance keeps the overlap facts (it counts as 0 anyway)": Case(
        (_row(BEFORE, -5.0),),
        (-5.0, BEFORE, "negative"),
        lines=(Line(**PARTLY),),
        cfg=ON,
        extra=(LINE_QTY, False, "delayed_line_netted"),
    ),
    "net: an unknown reading carries no overlap and drops nothing": Case(
        (_row(AS_OF + DAY, 40.0),),
        (*Unknown, "unknown_before_anchor"),
        lines=(Line(**PARTLY), Line(key=OTHER, **PARTLY)),
        cfg=ON,
        extra=(None, False, None),
    ),
    "net: a fully received other line is no overlap": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(), Line(key=OTHER, d_first_receipt=BEFORE - DAY, d_received=BEFORE)),
        cfg=ON,
        extra=(0.0, False, None),
    ),
    "po_line item: the email's item differs, the PO line's item is read": Case(
        (_row(BEFORE, 40.0), _row(BEFORE, 9.0, item=OTHER_ITEM)),
        (40.0, BEFORE, "ok"),
        event_item=OTHER_ITEM,
        cfg=ON,
        extra=(0.0, False, "po_line_item"),
    ),
    "po_line item: an overlap is looked for on the PO line's item": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(), Line(key=OTHER, **PARTLY)),
        event_item=OTHER_ITEM,
        cfg=ON,
        extra=(0.0, True, "po_line_item,other_lines_dropped"),
    ),
    "po_line item: no PO line is still unknown": Case(
        (_row(BEFORE, 40.0),),
        (*Unknown, "unknown_item_mismatch"),
        lines=(Line(key=OTHER),),
        cfg=ON,
    ),
    "net: receipt unknown, the event's quantity below the line's: only that is taken out": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(**PARTLY),),
        qty_used=12.0,
        cfg=ON,
        extra=(12.0, False, "delayed_line_netted"),
    ),
    "today mode: receipt known, the event counts the full line: the received part comes out": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(d_first_receipt=BEFORE - DAY, d_received=BEFORE, qty_received=10.0),),
        qty_used=LINE_QTY,
        cfg=ON,
        extra=(10.0, False, "delayed_line_netted"),
    ),
    "today mode: receipt known, the event counts only the open remainder: nothing out": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(d_first_receipt=BEFORE - DAY, d_received=BEFORE, qty_received=10.0),),
        qty_used=20.0,
        cfg=ON,
        extra=(0.0, False, None),
    ),
    "today mode: a closed short line is no overlap": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(
            Line(d_first_receipt=BEFORE, d_received=BEFORE, qty_received=10.0, closed_flag="S"),
        ),
        qty_used=LINE_QTY,
        cfg=ON,
        extra=(0.0, False, None),
    ),
    "today mode: the old rule (unknown) ignores a known receipt": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        lines=(Line(d_first_receipt=BEFORE - DAY, d_received=BEFORE, qty_received=10.0),),
        qty_used=LINE_QTY,
        cfg=replace(ON, stock_overlap="unknown"),
        extra=(0.0, False, None),
    ),
    "backfill on: a backfilled row is read and named": Case(
        (_row(BEFORE, 40.0),),
        (40.0, BEFORE, "ok"),
        cfg=ON,
        sources=("backfilled",),
        extra=(0.0, False, "backfilled"),
    ),
    "backfill on: a reconstructed row after it wins, no basis": Case(
        (_row(BEFORE - DAY, 40.0), _row(BEFORE, 25.0)),
        (25.0, BEFORE, "ok"),
        cfg=ON,
        sources=("backfilled", "reconstructed"),
        extra=(0.0, False, None),
    ),
    "backfill off: the backfilled rows are not there, the anchor moves": Case(
        (_row(BEFORE, 40.0), _row(AS_OF + DAY, 25.0)),
        (*Unknown, "unknown_before_anchor"),
        cfg=replace(ON, stock_backfill="off"),
        sources=("backfilled", "reconstructed"),
    ),
    "backfill off: a package without the source column reads every row": Case(
        (_row(BEFORE, 40.0),), (40.0, BEFORE, "ok"), cfg=replace(ON, stock_backfill="off")
    ),
    # STOCK_WAREHOUSES (29 Nov 2026): only the usable warehouses' rows are readable
    "usable warehouses: the line's warehouse is usable": Case(
        (_row(BEFORE, 40.0), _row(BEFORE, 7.0, warehouse=SUB)),
        (40.0, BEFORE, "ok"),
        cfg=replace(ON, stock_warehouses=(MAIN, SUB)),
    ),
    "usable warehouses: a line delivered to a warehouse not usable reads no stock": Case(
        (_row(BEFORE, 40.0), _row(BEFORE, 7.0, warehouse=SUB)),
        (*Unknown, "unknown_other_warehouse"),
        lines=(Line(warehouse=SUB),),
        cfg=replace(ON, stock_warehouses=(MAIN,)),
    ),
    "usable warehouses: never another warehouse's stock instead": Case(
        (_row(BEFORE, 40.0), _row(BEFORE, 7.0, warehouse=SUB)),
        (7.0, BEFORE, "ok"),
        lines=(Line(warehouse=SUB),),
        cfg=replace(ON, stock_warehouses=(SUB,)),
    ),
    "usable warehouses: codes compared with upper(trim())": Case(
        (_row(BEFORE, 7.0, warehouse=" t001 "),),
        (7.0, BEFORE, "ok"),
        lines=(Line(warehouse="T001"),),
        cfg=replace(ON, stock_warehouses=("T001",)),
    ),
    "usable warehouses: the max age counts only usable rows": Case(
        (_row(AS_OF - 20 * DAY, 40.0), _row(AS_OF - DAY, 7.0, warehouse=SUB)),
        (*Unknown, "unknown_stale"),
        cfg=replace(ON, stock_warehouses=(MAIN,)),
    ),
    "usable warehouses: none of the table usable = no table to read": Case(
        (_row(BEFORE, 40.0),),
        (*Unknown, "unknown_no_table"),
        cfg=replace(ON, stock_warehouses=(DEPOT,)),
    ),
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [("", ()), (" , ", ()), ("1", ("1",)), (" t001 ,1,1, ", ("1", "T001"))],
)
def test_parse_warehouses(text: str, expected: tuple[str, ...]) -> None:
    assert parse_warehouses(text) == expected


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_stock_supply(case: Case) -> None:
    reading = _read(case)
    assert (reading.on_hand, reading.day, reading.note) == case.expected
    assert reading.note in STOCK_NOTES
    assert reading.known is (reading.note in ("ok", "negative"))
    if case.extra is not None:
        overlap = reading.overlap if reading.known else None
        assert (overlap, reading.drop_partly_received, reading.basis) == case.extra
    if not reading.known:
        assert (reading.overlap, reading.drop_partly_received, reading.basis) == (0.0, False, None)


def test_the_first_rule_that_holds_gives_the_note() -> None:
    """Table-level reasons first, then the item, the warehouse, the overlap, the row."""
    everything = Case(
        (_row(AS_OF - 9 * DAY, 40.0),),
        (*Unknown, "unknown_stale"),
        lines=(Line(warehouse=DEPOT, **PARTLY),),
        event_item=OTHER_ITEM,
    )
    order = [
        (everything, "unknown_stale"),
        (replace(everything, stock=(_row(BEFORE, 40.0),)), "unknown_item_mismatch"),
        (
            replace(everything, stock=(_row(BEFORE, 40.0),), event_item=ITEM),
            "unknown_other_warehouse",
        ),
        (
            replace(
                everything,
                stock=(_row(BEFORE, 9.0, item=OTHER_ITEM),),
                event_item=ITEM,
                lines=(Line(**PARTLY),),
            ),
            "unknown_overlap",
        ),
    ]
    for case, note in order:
        assert _read(case).note == note


@pytest.mark.parametrize(
    ("on_hand", "overdue", "usable"),
    [(40.0, 0.0, 40.0), (40.0, 15.0, 25.0), (40.0, 90.0, 0.0), (-12.5, 0.0, 0.0),
     (-12.5, 5.0, 0.0), (0.0, 0.0, 0.0), (None, 0.0, None)],
)  # fmt: skip
def test_usable_stock(on_hand: float | None, overdue: float, usable: float | None) -> None:
    """Negative counts as 0, overdue demand is served first, never below 0 (C9)."""
    note = "unknown_no_row" if on_hand is None else ("negative" if on_hand < 0 else "ok")
    assert StockReading(on_hand, None, note, overdue).usable == usable


@pytest.mark.parametrize(
    ("on_hand", "overdue", "overlap", "usable"),
    [(40.0, 0.0, 30.0, 10.0), (40.0, 15.0, 30.0, 0.0), (40.0, 0.0, 90.0, 0.0),
     (-5.0, 0.0, 30.0, 0.0), (None, 0.0, 30.0, None)],
)  # fmt: skip
def test_usable_stock_takes_the_overlap_out(
    on_hand: float | None, overdue: float, overlap: float, usable: float | None
) -> None:
    """The partly received delayed line's quantity leaves the stock too, never below 0."""
    note = "unknown_no_row" if on_hand is None else ("negative" if on_hand < 0 else "ok")
    assert StockReading(on_hand, None, note, overdue, overlap).usable == usable


def test_one_reading_per_event_in_event_order() -> None:
    case = Case((_row(BEFORE, 40.0), _row(BEFORE, 9.0, item=OTHER_ITEM)), (40.0, BEFORE, "ok"))
    con, one = _con(case)
    a, s, n, r = DELAYED
    events = pa.table(
        {
            "event_id": pa.array([3, 1, 2], pa.int64()),
            "as_of": pa.array([AS_OF, AS_OF, BEFORE - DAY], pa.date32()),
            "item": [ITEM, OTHER_ITEM, ITEM],
            "a": [a] * 3,
            "s": [s] * 3,
            "n": [n] * 3,
            "r": [r] * 3,
        }
    )
    try:
        table = stock_supply(con, events, BEFORE_27_NOV, TABLES)
    finally:
        con.close()
    assert table.column("event_id").to_pylist() == [1, 2, 3]
    assert table.column("note").to_pylist() == [
        "unknown_item_mismatch",
        "unknown_before_anchor",
        "ok",
    ]
    assert one.num_rows == 1
