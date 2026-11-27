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

The stock item is the delayed PO line's item (`stock_item = po_line`, the default: the PO line is
what arrives); with `stock_item = event` it is the event's item (the email's), as before 27 Nov
2026. Rows marked `source = 'backfilled'` (before the reconstructed table's anchor, "our estimate
(backfilled)", `backfill.py`) are read only with `stock_backfill = on` (the default).

The reading is unknown (the engine then keeps the worst case, stock = 0) when:

- `unknown_no_table`: the package has no `stock_projection`, or it is empty
- `unknown_before_anchor`: `as_of` is before the table's first readable `snapshot_on`
- `unknown_stale`: `as_of` is more than `stock_max_age_days` after the table's last `day`
- `unknown_item_mismatch`: the event has no PO line, or (`stock_item = event` only) the event
  item is not the PO line's item
- `unknown_other_warehouse`: the PO line's delivery warehouse is not in the table
- `unknown_overlap` (`stock_overlap = unknown` only): the delayed line, or another open line of
  the stock item, is partly received at `as_of`: its received part is in the stock and its full
  quantity is still open supply
- `unknown_no_row`: no row of the item in that warehouse on or before `as_of`

The first rule that holds gives the note. A known reading is `ok`, or `negative` when the balance
is below zero: it is returned as read, the engine counts it as 0 (`StockReading.usable`).

Partly received lines with `stock_overlap = net` (the default): the package carries no receipt
quantity known at as_of (only the first and the last receipt day), so the double count is removed
pessimistically. The delayed line's ordered quantity (at least its received part) is taken out of
the stock (`StockReading.overlap`); another partly received open line of the stock item leaves
the other supply (`drop_partly_received`). Neither can count what is not there. `basis` lists
what was done: `backfilled`, `po_line_item`, `delayed_line_netted`, `other_lines_dropped`.

Overdue demand (`overdue_demand`): component lines of the item that are open on as_of and were
needed before the engine's window (`need < as_of - lookback_days`) are not in the event's demand
list, yet they will draw on the same stock. They take it first: usable stock =
`max(max(on_hand, 0) - overdue - overlap, 0)`. It is a netting of the stock only, with no age limit
(pessimistic), and `cfg.stock_overdue = False` switches it off to measure it apart.

Stock is applied to the delayed item only: stock of sub-assemblies and finished goods (levels
2+, BOM demand) is not modelled, and demand is not split by warehouse.
"""

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import duckdb
import pyarrow as pa

from steps.s05_stock_and_other_supply.supply import PARTLY_RECEIVED
from steps.s06_production_orders.demand import OPEN_COMPONENT_LINES, _po_head, need_date_sql
from steps.shared.contract import schema as cs
from steps.shared.engine.schema import EngineConfig
from steps.shared.engine.sql import Columns, _same, _shape

STOCK_SUPPLY_COLUMNS: Columns = (
    ("event_id", pa.int64()),
    ("on_hand", pa.float64()),
    ("day", pa.date32()),
    ("note", pa.string()),
    ("overlap", pa.float64()),
    ("drop_partly_received", pa.bool_()),
    ("basis", pa.string()),
)
BACKFILLED = "backfilled"  # `stock_projection.source` of the rows before the anchor (backfill.py)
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
_PARTLY_RECEIVED = PARTLY_RECEIVED


# Step 5 · Stock and other supply:
@dataclass(frozen=True)
class StockReading:
    """The stock of one event: `on_hand` as read (None = unknown, may be negative), the `day`
    of the balance, the `note` (`STOCK_NOTES`), the open demand overdue at as_of that takes
    the stock first (`overdue_demand`), the partly received delayed line's quantity taken out
    (`overlap`), whether the other partly received lines leave the other supply
    (`drop_partly_received`) and how the reading was made (`basis`; None = directly)."""

    on_hand: float | None
    day: date | None
    note: str
    overdue: float = 0.0
    overlap: float = 0.0
    drop_partly_received: bool = False
    basis: str | None = None

    @property
    def known(self) -> bool:
        return self.on_hand is not None

    @property
    def usable(self) -> float | None:
        """What the engine may give to the event's demands: a negative balance counts as 0,
        overdue demand is served first, the partly received delayed line's quantity is taken
        out, never below 0. None = unknown."""
        if self.on_hand is None:
            return None
        return max(max(self.on_hand, 0.0) - self.overdue - self.overlap, 0.0)


# Step 5 · Stock and other supply:
def stock_supply(
    con: duckdb.DuckDBPyConnection, events: pa.Table, cfg: EngineConfig, tables: tuple[str, ...]
) -> pa.Table:
    """One reading per event (see the module doc). `tables` = the package's tables: without
    `stock_projection` nothing is queried."""
    if cs.STOCK_PROJECTION.name not in tables:
        ids = events.column("event_id")
        n = len(ids)
        blank = pa.table(
            {
                "event_id": ids,
                "on_hand": pa.nulls(n, pa.float64()),
                "day": pa.nulls(n, pa.date32()),
                "note": pa.array([NO_TABLE] * n, pa.string()),
                "overlap": pa.nulls(n, pa.float64()),
                "drop_partly_received": pa.array([False] * n, pa.bool_()),
                "basis": pa.nulls(n, pa.string()),
            }
        )
        return _shape(blank, STOCK_SUPPLY_COLUMNS)
    con.register("events", events)
    # `source` is optional (B15): a package without it has no backfilled rows
    has_source = "source" in {r[0] for r in con.execute("DESCRIBE stock_projection").fetchall()}
    source = "s.source" if has_source else "CAST(NULL AS VARCHAR)"
    skip = (
        f"WHERE {source} IS DISTINCT FROM '{BACKFILLED}'"
        if cfg.stock_backfill == "off" and has_source
        else ""
    )
    by_po_line = cfg.stock_item == "po_line"
    net = cfg.stock_overlap == "net"
    mismatch = "l.po_item IS NULL" + ("" if by_po_line else " OR l.item IS DISTINCT FROM l.po_item")
    overlap_unknown = "false" if net else "l.overlap OR o.event_id IS NOT NULL"
    sql = f"""
        WITH readable AS (
            SELECT s.snapshot_on, upper(trim(s.item)) AS item,
                   upper(trim(s.warehouse)) AS warehouse, s.day, s.on_hand, {source} AS source
            FROM stock_projection s {skip}),
        span AS (SELECT min(snapshot_on) AS first_snapshot, max(day) AS last_day FROM readable),
        places AS (SELECT DISTINCT warehouse FROM readable),
        joined AS (
            SELECT e.event_id, e.as_of, upper(trim(e.item)) AS item,
                   any_value(upper(trim(p.item))) AS po_item,
                   any_value(upper(trim(p.warehouse))) AS warehouse,
                   any_value(p.qty) AS line_qty,
                   coalesce(bool_or({_PARTLY_RECEIVED}), false) AS overlap
            FROM events e LEFT JOIN po_lines p ON {_same("p", "e", _PO_KEY)}
            GROUP BY e.event_id, e.as_of, e.item),
        line AS (
            SELECT *, {"coalesce(po_item, item)" if by_po_line else "item"} AS stock_item
            FROM joined),
        other AS (
            SELECT l.event_id
            FROM line l JOIN events e USING (event_id)
            JOIN po_lines p ON upper(trim(p.item)) = l.stock_item
            WHERE p.d_order <= e.as_of AND NOT ({_same("p", "e", _PO_KEY)})
              AND {_PARTLY_RECEIVED}
            GROUP BY 1),
        snapshot AS (
            SELECT l.event_id, max(s.snapshot_on) AS snapshot_on
            FROM line l JOIN readable s ON s.item = l.stock_item AND s.warehouse = l.warehouse
            WHERE s.snapshot_on <= l.as_of
            GROUP BY 1),
        balance AS (
            SELECT l.event_id, s.day, sum(s.on_hand) AS on_hand,
                   coalesce(bool_or(s.source = '{BACKFILLED}'), false) AS backfilled
            FROM line l JOIN snapshot n USING (event_id) JOIN readable s
              ON s.item = l.stock_item AND s.warehouse = l.warehouse
             AND s.snapshot_on = n.snapshot_on
            WHERE s.day <= l.as_of
            GROUP BY 1, 2
            QUALIFY row_number() OVER (PARTITION BY l.event_id ORDER BY s.day DESC) = 1),
        noted AS (
            SELECT l.event_id, b.on_hand, b.day, b.backfilled, l.overlap, l.line_qty,
                   l.stock_item IS DISTINCT FROM l.item AS po_line_item,
                   o.event_id IS NOT NULL AS other_overlap,
                   CASE WHEN span.first_snapshot IS NULL THEN '{NO_TABLE}'
                        WHEN l.as_of < span.first_snapshot THEN 'unknown_before_anchor'
                        WHEN l.as_of > span.last_day + {int(cfg.stock_max_age_days)}
                          THEN 'unknown_stale'
                        WHEN {mismatch} THEN 'unknown_item_mismatch'
                        WHEN l.warehouse IS NULL
                          OR l.warehouse NOT IN (SELECT warehouse FROM places)
                          THEN 'unknown_other_warehouse'
                        WHEN {overlap_unknown} THEN 'unknown_overlap'
                        WHEN b.event_id IS NULL THEN 'unknown_no_row'
                        WHEN b.on_hand < 0 THEN 'negative'
                        ELSE 'ok' END AS note
            FROM line l CROSS JOIN span
            LEFT JOIN other o USING (event_id) LEFT JOIN balance b USING (event_id)),
        known AS (SELECT *, note IN ('ok', 'negative') AS is_known FROM noted)
        SELECT event_id,
               CASE WHEN is_known THEN on_hand END AS on_hand,
               CASE WHEN is_known THEN day END AS day, note,
               CASE WHEN is_known AND overlap THEN coalesce(line_qty, 0)
                    WHEN is_known THEN 0 END AS overlap,
               is_known AND other_overlap AS drop_partly_received,
               CASE WHEN is_known THEN nullif(concat_ws(',',
                   CASE WHEN backfilled THEN '{BACKFILLED}' END,
                   CASE WHEN po_line_item THEN 'po_line_item' END,
                   CASE WHEN overlap THEN 'delayed_line_netted' END,
                   CASE WHEN other_overlap THEN 'other_lines_dropped' END), '') END AS basis
        FROM known ORDER BY event_id"""  # noqa: S608
    return _shape(con.sql(sql).to_arrow_table(), STOCK_SUPPLY_COLUMNS)


# Step 5 · Stock and other supply:
def readings(table: pa.Table) -> dict[int, StockReading]:
    """`stock_supply` rows by event id."""
    return {
        int(r["event_id"]): StockReading(
            on_hand=float(r["on_hand"]) if r["on_hand"] is not None else None,
            day=r["day"],
            note=str(r["note"]),
            overlap=float(r["overlap"] or 0.0),
            drop_partly_received=bool(r["drop_partly_received"]),
            basis=r["basis"],
        )
        for r in table.to_pylist()
    }


# Step 5 · Stock and other supply:
def kept_supply(rows: list[dict[str, Any]], reading: StockReading | None) -> list[dict[str, Any]]:
    """The event's other-supply rows (`other_supply(..., flag_partly_received=True)`) the engine
    counts: without the partly received lines when the reading drops them (STOCK_OVERLAP=net,
    stock known), else all."""
    if reading is None or not reading.drop_partly_received:
        return rows
    return [r for r in rows if not r.get("partly_received")]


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
