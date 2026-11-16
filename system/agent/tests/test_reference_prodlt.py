"""`reference.links._prod_lead_time`: the BOM lead time reads only orders completed by as_of.

Post-parity fix (docs/reference/post-parity/prodlt-hindsight.md). The reference takes the median
planned lead time (`d_original - d_plan_start`) of every on-time order (`d_completed <= d_original +
7`), whenever it finished. The port keeps the on-time rule and adds `d_completed <= as_of`. Each
case gives the reference's value next to the port's, so the hindsight it removes is visible.
"""

from datetime import date, timedelta

import duckdb
import pytest

from steps.s06_production_orders.demand import _prod_lead_time

D = date
AS_OF = D(2025, 6, 1)
ITEM = "PD0001AA"

# the reference's `prodlt` query (build_supply_demand_links.py), for the contrast only
REFERENCE_SQL = """
    SELECT median(d_original - d_plan_start) FROM production_orders
    WHERE d_original >= d_plan_start AND d_completed <= d_original + 7 AND item = ?"""

# (lead time in days, completion offset from as_of in days, days late vs d_original)
Order = tuple[int, int, int]


def _con(orders: list[Order], as_of: date = AS_OF, item: str = ITEM) -> duckdb.DuckDBPyConnection:
    """production_orders + one event on `as_of` whose BOM top item is `item`."""
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE production_orders (item VARCHAR, d_plan_start DATE, d_original DATE,"
        " d_completed DATE)"
    )
    for lead_time, completed_offset, days_late in orders:
        completed = as_of + timedelta(days=completed_offset)
        original = completed - timedelta(days=days_late)
        start = original - timedelta(days=lead_time)
        con.execute(
            "INSERT INTO production_orders VALUES (?, ?, ?, ?)", [item, start, original, completed]
        )
    con.execute("CREATE TABLE events AS SELECT 1::BIGINT AS event_id, ?::DATE AS as_of", [as_of])
    con.execute("CREATE TABLE wu AS SELECT 1::BIGINT AS event_id, ? AS top_item", [item.upper()])
    return con


def _port(con: duckdb.DuckDBPyConnection) -> float | None:
    _prod_lead_time(con)
    rows = con.execute("SELECT lt FROM prodlt WHERE event_id = 1").fetchall()
    return float(rows[0][0]) if rows else None


def _reference(con: duckdb.DuckDBPyConnection) -> float | None:
    (value,) = con.execute(REFERENCE_SQL, [ITEM]).fetchone() or (None,)
    return None if value is None else float(value)


@pytest.mark.parametrize(
    ("orders", "expected_reference", "expected_port"),
    [
        pytest.param(
            [(10, -5, 0), (20, 30, 0)],
            15.0,
            10.0,
            id="a completion after as_of: the reference reads it, the port does not",
        ),
        pytest.param(
            [(10, -5, 0), (20, -40, 3)],
            15.0,
            15.0,
            id="every completion before as_of: no change",
        ),
        pytest.param(
            [(10, 0, 0), (20, 1, 0)],
            15.0,
            10.0,
            id="completed on as_of counts, the day after does not",
        ),
        pytest.param(
            [(12, 3, 0), (30, 90, 2)],
            21.0,
            None,
            id="no order completed by as_of: no row, the default lead time applies",
        ),
        pytest.param(
            [(10, -5, 0), (40, -2, 8)],
            10.0,
            10.0,
            id="a late order (> 7 days after d_original) is left out on both sides",
        ),
    ],
)
def test_prod_lead_time_reads_only_orders_completed_by_as_of(
    orders: list[Order], expected_reference: float | None, expected_port: float | None
) -> None:
    con = _con(orders)
    assert _reference(con) == expected_reference
    assert _port(con) == expected_port


def test_prod_lead_time_is_per_event() -> None:
    """Two events on the same top item: each sees only the orders completed by its own as_of."""
    con = _con([(10, -5, 0), (20, 30, 0)])
    later = AS_OF + timedelta(days=60)
    con.execute("INSERT INTO events VALUES (2, ?)", [later])
    con.execute("INSERT INTO wu VALUES (2, ?)", [ITEM])
    _prod_lead_time(con)
    rows = dict(con.execute("SELECT event_id, lt FROM prodlt ORDER BY 1").fetchall())
    assert rows == {1: 10.0, 2: 15.0}


def test_prod_lead_time_matches_codes_with_upper_trim() -> None:
    """The BOM top item is normalised; the production order's code may not be."""
    con = _con([(10, -5, 0)], item=f" {ITEM.lower()} ")
    con.execute("UPDATE wu SET top_item = ?", [ITEM])
    assert _port(con) == 10.0
