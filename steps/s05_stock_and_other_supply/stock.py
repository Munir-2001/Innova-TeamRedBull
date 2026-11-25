# Step 5 · Stock and other supply: the stock on hand of the event item at the end of the as_of day,
#   in the warehouse the delayed PO line delivers to, or why it is unknown (STOCK_MODE=on only).
# Input -> output: events + po_lines + stock_projection in DuckDB -> one reading per event
#   (event_id, on_hand, day, note).
# Called by: shared/engine/run.py, shared/data/contract_data.py (never with STOCK_MODE=off).
"""Stock on hand per event (post-parity, #1; docs/reference/data-contract.md B5).

The reading is the latest `stock_projection` row known on the email day: the latest
`snapshot_on <= as_of` of the item in the delayed line's warehouse, then its latest
`day <= as_of`. A row after `as_of` is never read. The balance is "our estimate": the build
reconstructs it from the ERP movements, so it is the stock as last edited, not what a planner saw.

The reading is unknown (the engine then keeps the worst case, stock = 0) when:

- `unknown_no_table`: the package has no `stock_projection`, or it is empty
- `unknown_before_anchor`: `as_of` is before the table's first `snapshot_on`
- `unknown_stale`: `as_of` is more than `stock_max_age_days` after the table's last `day`
- `unknown_item_mismatch`: the event item (the email's) is not the PO line's item, or the event
  has no PO line
- `unknown_other_warehouse`: the PO line's delivery warehouse is not in the table
- `unknown_overlap`: the delayed line, or another open line of the item, is partly received at
  `as_of`: its received part is in the stock and its full quantity is still open supply
- `unknown_no_row`: no row of the item in that warehouse on or before `as_of`

The first rule that holds gives the note. A known reading is `ok`, or `negative` when the balance
is below zero: it is returned as read, the engine counts it as 0 (`StockReading.usable`).

Overdue demand (`overdue_demand`): component lines of the item that are open on as_of and were
needed before the engine's window (`need < as_of - lookback_days`) are not in the event's demand
list, yet they will draw on the same stock. They take it first: usable stock =
`max(max(on_hand, 0) - overdue, 0)`. It is a netting of the stock only, with no age limit
(pessimistic), and `cfg.stock_overdue = False` switches it off to measure it apart.

Stock is applied to the delayed item only: stock of sub-assemblies and finished goods (levels
2+, BOM demand) is not modelled, and demand is not split by warehouse.
"""

from dataclasses import dataclass, replace
from datetime import date

import duckdb
import pyarrow as pa

from steps.s06_production_orders.demand import OPEN_COMPONENT_LINES, _po_head, need_date_sql
from steps.shared.contract import schema as cs
from steps.shared.engine.schema import EngineConfig
from steps.shared.engine.sql import Columns, _eq, _same, _shape

STOCK_SUPPLY_COLUMNS: Columns = (
    ("event_id", pa.int64()),
    ("on_hand", pa.float64()),
    ("day", pa.date32()),
    ("note", pa.string()),
)
NO_TABLE = "unknown_no_table"
STOCK_NOTES = (
    "ok",
    "negative",
    NO_TABLE,
    "unknown_before_anchor",
    "unknown_stale",
    "unknown_item_mismatch",
    "unknown_other_warehouse",
    "unknown_overlap",
    "unknown_no_row",
)
_PO_KEY = ("a", "s", "n", "r")
_PARTLY_RECEIVED = (
    "p.d_first_receipt <= e.as_of AND (p.d_received IS NULL OR p.d_received > e.as_of)"
)
"""A first receipt known at as_of and the last one not yet: the only receipt fact the replay may
read before the line is fully received."""


# Step 5 · Stock and other supply:
@dataclass(frozen=True)
class StockReading:
    """The stock of one event: `on_hand` as read (None = unknown, may be negative), the `day`
    of the balance, the `note` (`STOCK_NOTES`) and the open demand overdue at as_of that takes
    the stock first (`overdue_demand`)."""

    on_hand: float | None
    day: date | None
    note: str
    overdue: float = 0.0

    @property
    def known(self) -> bool:
        return self.on_hand is not None

    @property
    def usable(self) -> float | None:
        """What the engine may give to the event's demands: a negative balance counts as 0,
        overdue demand is served first, never below 0. None = unknown."""
        if self.on_hand is None:
            return None
        return max(max(self.on_hand, 0.0) - self.overdue, 0.0)


# Step 5 · Stock and other supply:
def stock_supply(
    con: duckdb.DuckDBPyConnection, events: pa.Table, cfg: EngineConfig, tables: tuple[str, ...]
) -> pa.Table:
    """One reading per event (see the module doc). `tables` = the package's tables: without
    `stock_projection` nothing is queried."""
    if cs.STOCK_PROJECTION.name not in tables:
        ids = events.column("event_id")
        blank = pa.table(
            {
                "event_id": ids,
                "on_hand": pa.nulls(len(ids), pa.float64()),
                "day": pa.nulls(len(ids), pa.date32()),
                "note": pa.array([NO_TABLE] * len(ids), pa.string()),
            }
        )
        return _shape(blank, STOCK_SUPPLY_COLUMNS)
    con.register("events", events)
    sql = f"""
        WITH span AS (SELECT min(snapshot_on) AS first_snapshot, max(day) AS last_day
                      FROM stock_projection),
        places AS (SELECT DISTINCT upper(trim(warehouse)) AS warehouse FROM stock_projection),
        line AS (
            SELECT e.event_id, e.as_of, upper(trim(e.item)) AS item,
                   any_value(upper(trim(p.item))) AS po_item,
                   any_value(upper(trim(p.warehouse))) AS warehouse,
                   coalesce(bool_or({_PARTLY_RECEIVED}), false) AS overlap
            FROM events e LEFT JOIN po_lines p ON {_same("p", "e", _PO_KEY)}
            GROUP BY e.event_id, e.as_of, e.item),
        other AS (
            SELECT e.event_id
            FROM events e JOIN po_lines p ON {_eq("p.item=e.item")}
            WHERE p.d_order <= e.as_of AND NOT ({_same("p", "e", _PO_KEY)})
              AND {_PARTLY_RECEIVED}
            GROUP BY 1),
        snapshot AS (
            SELECT l.event_id, max(s.snapshot_on) AS snapshot_on
            FROM line l JOIN stock_projection s
              ON upper(trim(s.item)) = l.item AND upper(trim(s.warehouse)) = l.warehouse
            WHERE s.snapshot_on <= l.as_of
            GROUP BY 1),
        balance AS (
            SELECT l.event_id, s.day, sum(s.on_hand) AS on_hand
            FROM line l JOIN snapshot n USING (event_id) JOIN stock_projection s
              ON upper(trim(s.item)) = l.item AND upper(trim(s.warehouse)) = l.warehouse
             AND s.snapshot_on = n.snapshot_on
            WHERE s.day <= l.as_of
            GROUP BY 1, 2
            QUALIFY row_number() OVER (PARTITION BY l.event_id ORDER BY s.day DESC) = 1),
        noted AS (
            SELECT l.event_id, b.on_hand, b.day,
                   CASE WHEN span.first_snapshot IS NULL THEN '{NO_TABLE}'
                        WHEN l.as_of < span.first_snapshot THEN 'unknown_before_anchor'
                        WHEN l.as_of > span.last_day + {int(cfg.stock_max_age_days)}
                          THEN 'unknown_stale'
                        WHEN l.po_item IS NULL OR l.item IS DISTINCT FROM l.po_item
                          THEN 'unknown_item_mismatch'
                        WHEN l.warehouse IS NULL
                          OR l.warehouse NOT IN (SELECT warehouse FROM places)
                          THEN 'unknown_other_warehouse'
                        WHEN l.overlap OR o.event_id IS NOT NULL THEN 'unknown_overlap'
                        WHEN b.event_id IS NULL THEN 'unknown_no_row'
                        WHEN b.on_hand < 0 THEN 'negative'
                        ELSE 'ok' END AS note
            FROM line l CROSS JOIN span
            LEFT JOIN other o USING (event_id) LEFT JOIN balance b USING (event_id))
        SELECT event_id,
               CASE WHEN note IN ('ok', 'negative') THEN on_hand END AS on_hand,
               CASE WHEN note IN ('ok', 'negative') THEN day END AS day, note
        FROM noted ORDER BY event_id"""  # noqa: S608
    return _shape(con.sql(sql).to_arrow_table(), STOCK_SUPPLY_COLUMNS)


# Step 5 · Stock and other supply:
def readings(table: pa.Table) -> dict[int, StockReading]:
    """`stock_supply` rows by event id."""
    return {
        int(r["event_id"]): StockReading(
            on_hand=float(r["on_hand"]) if r["on_hand"] is not None else None,
            day=r["day"],
            note=str(r["note"]),
        )
        for r in table.to_pylist()
    }


# Step 5 · Stock and other supply:
def stock_readings(
    con: duckdb.DuckDBPyConnection, events: pa.Table, cfg: EngineConfig, tables: tuple[str, ...]
) -> dict[int, StockReading]:
    """What the runners pass to `impact_event`: one `StockReading` per event id, with the
    overdue demand of the events whose stock is known. Call it only with `cfg.stock_mode = on`."""
    out = readings(stock_supply(con, events, cfg, tables))
    if not cfg.stock_overdue or not any(r.known for r in out.values()):
        return out
    overdue = {
        int(r["event_id"]): float(r["qty"]) for r in overdue_demand(con, events, cfg).to_pylist()
    }
    return {
        event_id: replace(r, overdue=overdue.get(event_id, 0.0)) if r.known else r
        for event_id, r in out.items()
    }


OVERDUE_COLUMNS: Columns = (("event_id", pa.int64()), ("qty", pa.float64()))


# Step 5 · Stock and other supply:
def overdue_demand(con: duckdb.DuckDBPyConnection, events: pa.Table, cfg: EngineConfig) -> pa.Table:
    """Per event, the open component demand of its item needed before the engine's window:
    the same open lines as level-1 demand (`OPEN_COMPONENT_LINES`), need date (planned
    completion - 1) before `as_of - lookback_days`. Events without any are left out."""
    con.register("events", events)
    _po_head(con)
    sql = f"""
        SELECT e.event_id, sum(c.qty_required) AS qty
        {OPEN_COMPONENT_LINES}
          AND {need_date_sql("h", cfg)} < e.as_of - {int(cfg.lookback_days)}
        GROUP BY 1 HAVING sum(c.qty_required) > 0
        ORDER BY 1"""  # noqa: S608
    return _shape(con.sql(sql).to_arrow_table(), OVERDUE_COLUMNS)


# Step 5 · Stock and other supply:
def stock_span(
    con: duckdb.DuckDBPyConnection, tables: tuple[str, ...]
) -> tuple[date | None, date | None]:
    """(first `snapshot_on`, last `day`) of the stock table, for the run report."""
    if cs.STOCK_PROJECTION.name not in tables:
        return None, None
    rows = con.execute("SELECT min(snapshot_on), max(day) FROM stock_projection").fetchall()
    return rows[0][0], rows[0][1]
