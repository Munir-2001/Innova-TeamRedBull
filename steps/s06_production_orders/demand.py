# Step 6 · Production orders: the production orders and their component lines that need the
#   delayed item as of the email date (level 1), and the production lead time the BOM demand uses.
# Input -> output: events + production_orders + production_components in DuckDB -> temp tables
#   po_head, dem1, prodlt.
# Called by: steps/pipeline/build_links.py.
"""Production-order demand, ported from silver's `build_supply_demand_links.py`
(docs/silver/2026-10-30/pipeline). Each step is a temp table on the engine's connection. Only data
known on `as_of` is read: orders created on or before it, not completed / issued at it."""

import duckdb

from steps.shared.engine.schema import EngineConfig
from steps.shared.engine.sql import _eq, _same


# Step 6 · Production orders:
def _po_head(con: duckdb.DuckDBPyConnection) -> None:
    # production order (a,s,n) -> first order line. reference: any_value(item) picks one line's
    # item when an order has several lines; d_plan_end is d_original (Cyberplan due at creation).
    start = "min(d_plan_start_original)" if _has_start(con) else "NULL::DATE"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE po_head AS
        SELECT a, s, n, arg_min(r, TRY_CAST(r AS INT)) AS r, any_value(item) AS item,
               any_value(order_code) AS prod_code,
               min(d_order) AS d_order, min(d_plan_start) AS d_plan_start,
               max(d_original) AS d_plan_end, max(d_completed) AS t_completed,
               {start} AS d_start_plan,
               bool_or(subcontracted) AS subcontracted, sum(qty) AS qty
        FROM production_orders GROUP BY a, s, n""")  # noqa: S608


# Step 6 · Production orders:
def _has_start(con: duckdb.DuckDBPyConnection) -> bool:
    """The planned start at creation, `production_orders.d_plan_start_original`, is an extra
    column outside the contract spec (25 Nov 2026): read when the file has it, never required.
    The export does not carry it yet."""
    columns = con.execute("DESCRIBE production_orders").fetchall()
    return any(c[0] == "d_plan_start_original" for c in columns)


NEED_BASIS_UNAVAILABLE = (
    "NEED_DATE_BASIS=production_start needs production_orders.d_plan_start_original (the planned "
    "start at creation); the package has none. d_plan_start is a final value and is never read."
)


# Step 6 · Production orders:
def need_date_sql(alias: str, cfg: EngineConfig) -> str:
    """The need date of a production order's components, as SQL on a `po_head` alias: planned
    completion - 1 (the reference, parity) or, with NEED_DATE_BASIS=production_start, the order's
    planned start at creation (`d_start_plan`), completion - 1 where the order has none."""
    if cfg.need_date_basis == "production_start":
        return f"coalesce({alias}.d_start_plan, {alias}.d_plan_end - 1)"
    return f"{alias}.d_plan_end - 1"


# Step 6 · Production orders:
def check_need_basis(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """Refuse NEED_DATE_BASIS=production_start on a package without a stable planned start."""
    if cfg.need_date_basis != "production_start":
        return
    rows = (
        con.execute("SELECT count(d_plan_start_original) FROM production_orders").fetchall()
        if _has_start(con)
        else [(0,)]
    )
    if rows[0][0] == 0:
        raise ValueError(NEED_BASIS_UNAVAILABLE)


OPEN_COMPONENT_LINES = """
        FROM events e
        JOIN production_components c ON {item}
        JOIN po_head h ON {order}
        WHERE h.d_order <= e.as_of AND (h.t_completed IS NULL OR h.t_completed > e.as_of)
          AND (c.d_issued IS NULL OR c.d_issued > e.as_of)""".format(
    item=_eq("c.component=e.item"), order=_same("h", "c")
)
"""The component lines of the event item that are open on as_of: order released, not completed,
line not fully issued. Level-1 demand takes those needed inside the window; the stock step
(`s05.stock.overdue_demand`) takes those needed before it. One text, so the two never drift."""


# Step 6 · Production orders:
def _level_one(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """Component lines for the event item: order released at as_of, not fully issued at as_of,
    need date within [as_of - lookback, as_of + horizon]."""
    need = need_date_sql("h", cfg)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE dem1 AS
        SELECT e.event_id, 1 AS level, e.item AS need_item, c.a AS pa, c.s AS ps, c.n AS pn,
               sum(c.qty_required) AS qty_needed, min({need}) AS need_date,
               bool_or(c.d_first_issue IS NOT NULL AND c.d_first_issue <= e.as_of) AS partly_issued,
               min(c.d_needed) AS need_date_final
        {OPEN_COMPONENT_LINES}
          AND {need} BETWEEN e.as_of - {int(cfg.lookback_days)}
                                   AND e.as_of + {int(cfg.horizon_days)}
        GROUP BY ALL""")  # noqa: S608


# Step 6 · Production orders:
def _prod_lead_time(con: duckdb.DuckDBPyConnection) -> None:
    """Median production lead time per (event, top item), from orders completed by as_of.

    The reference keeps orders finished on time (`d_completed <= d_original + 7`) and takes the
    median of `d_original - d_plan_start` over all of them, whenever they finished: hindsight
    (post-parity fix, docs/reference/post-parity/prodlt-hindsight.md). Here the same on-time rule is
    applied only to orders completed on or before the event's as_of, so every date it reads (launch,
    planned completion, actual completion) is already known. No such order = the default lead
    time, as in the reference. Only the BOM top items of each event are computed (the only rows
    `_bom_links` joins). Grouped on the normalised code, as the join compares it."""
    con.execute("""
        CREATE OR REPLACE TEMP TABLE prodlt AS
        SELECT t.event_id, t.top_item AS item, median(o.d_original - o.d_plan_start) AS lt
        FROM (SELECT DISTINCT wu.event_id, wu.top_item, e.as_of
              FROM wu JOIN events e USING (event_id)) t
        JOIN production_orders o ON upper(trim(o.item)) = t.top_item
        WHERE o.d_original >= o.d_plan_start AND o.d_completed <= o.d_original + 7
          AND o.d_completed <= t.as_of
        GROUP BY 1, 2""")
