"""`reference.links.other_supply`: other open PO lines supply their open qty as of the event.

Post-parity fix (docs/reference/post-parity/open-qty.md). The reference counts every other line open
at as_of (`d_received` null or after as_of) for its full qty (`qty - qty_received * 0`) and drops
every line whose last receipt is on or before as_of. The port subtracts the receipts known at
as_of (the ContractData rule: `qty_received` and `closed_flag` are known once `d_received <=
as_of`), keeps a short line that is not closed for its open qty, and never subtracts a receipt
after as_of. Each case gives the reference's rows next to the port's.
"""

from datetime import date, timedelta

import duckdb
import pyarrow as pa
import pytest

from steps.s05_stock_and_other_supply.supply import other_supply

D = date
AS_OF = D(2025, 6, 1)
ITEM = "CP0001AA"
ARR = D(2025, 7, 1)
DELAYED = ("2025", "", "1000", "1")
OTHER = ("2025", "", "2000", "1")

# the reference's `other` query (build_impact_v0.py), for the contrast only
REFERENCE_SQL = """
    SELECT e.event_id, p.d_original AS arr, p.qty - coalesce(p.qty_received, 0) * 0 AS qty
    FROM events e JOIN po_lines p ON p.item = e.item
    WHERE p.d_order <= e.as_of AND (p.d_received IS NULL OR p.d_received > e.as_of)
      AND NOT (p.a = e.a AND p.s = e.s AND p.n = e.n AND p.r = e.r)
    ORDER BY ALL"""

PO_COLUMNS = "a, s, n, r, item, qty, qty_received, d_order, d_original, d_received, closed_flag"


def _line(
    key: tuple[str, str, str, str],
    qty: float,
    received: float | None,
    d_received: date | None,
    closed: str,
    d_order: date = AS_OF - timedelta(days=30),
) -> tuple[object, ...]:
    return (*key, ITEM, qty, received, d_order, ARR, d_received, closed)


def _con(*lines: tuple[object, ...]) -> tuple[duckdb.DuckDBPyConnection, pa.Table]:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE po_lines (a VARCHAR, s VARCHAR, n VARCHAR, r VARCHAR, item VARCHAR,"
        " qty DOUBLE, qty_received DOUBLE, d_order DATE, d_original DATE, d_received DATE,"
        " closed_flag VARCHAR)"
    )
    rows = [_line(DELAYED, 50.0, None, None, "C"), *lines]
    con.executemany(f"INSERT INTO po_lines ({PO_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    a, s, n, r = DELAYED
    events = pa.table(
        {
            "event_id": pa.array([1], pa.int64()),
            "as_of": pa.array([AS_OF], pa.date32()),
            "item": [ITEM],
            "a": [a],
            "s": [s],
            "n": [n],
            "r": [r],
        }
    )
    return con, events


def _port(con: duckdb.DuckDBPyConnection, events: pa.Table) -> list[float]:
    return [row["qty"] for row in other_supply(con, events).to_pylist()]


def _reference(con: duckdb.DuckDBPyConnection, events: pa.Table) -> list[float]:
    con.register("events", events)
    return [float(qty) for _e, _arr, qty in con.execute(REFERENCE_SQL).fetchall()]


BEFORE, AFTER = AS_OF - timedelta(days=5), AS_OF + timedelta(days=5)


@pytest.mark.parametrize(
    ("line", "expected_reference", "expected_port"),
    [
        pytest.param(
            _line(OTHER, 100.0, None, None, "C"),
            [100.0],
            [100.0],
            id="no receipt: full qty on both sides",
        ),
        pytest.param(
            _line(OTHER, 100.0, 40.0, BEFORE, "C"),
            [],
            [60.0],
            id="partly received by as_of, not closed: the port supplies the open qty",
        ),
        pytest.param(
            _line(OTHER, 100.0, 100.0, BEFORE, "S"),
            [],
            [],
            id="fully received by as_of: drops out on both sides",
        ),
        pytest.param(
            _line(OTHER, 100.0, 90.0, BEFORE, "S"),
            [],
            [],
            id="short but closed by as_of: drops out",
        ),
        pytest.param(
            _line(OTHER, 100.0, 120.0, BEFORE, "C"),
            [],
            [],
            id="over-received by as_of: nothing left to supply",
        ),
        pytest.param(
            _line(OTHER, 100.0, 100.0, AFTER, "S"),
            [100.0],
            [100.0],
            id="receipt after as_of: not subtracted, full qty",
        ),
        pytest.param(
            _line(OTHER, 100.0, 40.0, AFTER, "C"),
            [100.0],
            [100.0],
            id="partial receipt after as_of: not subtracted either",
        ),
        pytest.param(
            _line(OTHER, 100.0, 40.0, AS_OF, "C"),
            [],
            [60.0],
            id="a receipt on as_of is known",
        ),
        pytest.param(
            _line(OTHER, 100.0, None, None, "C", d_order=AS_OF + timedelta(days=1)),
            [],
            [],
            id="ordered after as_of: not supply",
        ),
    ],
)
def test_other_supply_is_the_open_qty_known_at_as_of(
    line: tuple[object, ...], expected_reference: list[float], expected_port: list[float]
) -> None:
    con, events = _con(line)
    assert _reference(con, events) == expected_reference
    assert _port(con, events) == expected_port


def test_the_delayed_line_is_never_other_supply() -> None:
    con, events = _con()
    assert _port(con, events) == []


def test_other_supply_keeps_the_original_date_and_one_row_per_line() -> None:
    con, events = _con(
        _line(OTHER, 100.0, 40.0, BEFORE, "C"),
        _line(("2025", "", "3000", "2"), 30.0, None, None, "C"),
    )
    rows = other_supply(con, events).to_pylist()
    assert rows == [
        {"event_id": 1, "arr": ARR, "qty": 30.0},
        {"event_id": 1, "arr": ARR, "qty": 60.0},
    ]


@pytest.mark.parametrize(
    ("days_past", "limit", "kept"),
    [(60, 60, True), (61, 60, False), (400, None, True), (0, 60, True), (-10, 60, True)],
)
def test_lines_long_past_their_date_are_not_supply(
    days_past: int, limit: int | None, kept: bool
) -> None:
    """OVERDUE_SUPPLY_MAX_DAYS (27 Nov 2026): an open line more than N days past its original date
    at as_of is likely dead and is not counted; None = every open line (parity)."""
    con, events = _con()
    con.execute(
        f"INSERT INTO po_lines ({PO_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (*OTHER, ITEM, 20.0, None, AS_OF - timedelta(days=500),
         AS_OF - timedelta(days=days_past), None, "N"),
    )  # fmt: skip
    rows = other_supply(con, events, max_overdue_days=limit).to_pylist()
    assert [r["qty"] for r in rows] == ([20.0] if kept else [])
