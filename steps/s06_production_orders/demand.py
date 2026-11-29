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
    # item when an order has several lines; d_plan_end is d_original (Cyberplan due at creation),
    # the latest of its lines. post-parity (29 Nov 2026): the earliest line's d_original and the
    # line count, for a several-line order's need date (`need_date_sql`, the uncertainty flag).
    start = "min(d_plan_start_original)" if _has_start(con) else "NULL::DATE"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE po_head AS
        SELECT a, s, n, arg_min(r, TRY_CAST(r AS INT)) AS r, any_value(item) AS item,
               any_value(order_code) AS prod_code,
               min(d_order) AS d_order, min(d_plan_start) AS d_plan_start,
               max(d_original) AS d_plan_end, max(d_completed) AS t_completed,
               {start} AS d_start_plan,
               bool_or(subcontracted) AS subcontracted, sum(qty) AS qty,
               min(d_original) AS d_plan_end_early, count(*) AS plan_lines
        FROM production_orders GROUP BY a, s, n""")  # noqa: S608


# Step 6 · Production orders:
def _po_moved(con: duckdb.DuckDBPyConnection) -> None:
    """Per event and production order with a Cyberplan move message (`mrp_moves`, ORDER_MOD_HIS)
    exported on or before the event's as_of and on or after the order's creation (contract B2;
    the creation bound drops an older order that had the same code). Each moved line takes the
    due date of its latest such message, the other lines keep `d_original`: the order's latest
    (`d_plan_end_moved`) and earliest (`d_plan_end_moved_early`) line, and the earliest moved
    line's due (`d_move_early`, the date Cyberplan's proposal implies). The engine dates with
    them only with NEED_DATE_MOVES=on; the `mrp_moved` flag reads `d_move_early` always. Needs
    `events`. A connection without `mrp_moves` (a unit test's partial contract) gets an empty
    table: no move is known."""
    if not _has_table(con, "mrp_moves"):
        con.execute("""
            CREATE OR REPLACE TEMP TABLE po_moved AS
            SELECT NULL::BIGINT AS event_id, NULL::VARCHAR AS a, NULL::VARCHAR AS s,
                   NULL::VARCHAR AS n, NULL::DATE AS d_plan_end_moved,
                   NULL::DATE AS d_plan_end_moved_early, NULL::DATE AS d_move_early
            WHERE false""")
        return
    con.execute("""
        CREATE OR REPLACE TEMP TABLE po_moved AS
        WITH m AS (
            SELECT upper(trim(CODE)) AS code,
                   TRY_CAST(left(DUEDATE, 10) AS DATE) AS due,
                   TRY_CAST(left(EXPDATE, 10) AS DATE) AS exp,
                   TRY_CAST(ID AS BIGINT) AS id
            FROM mrp_moves WHERE TRY_CAST(left(DUEDATE, 10) AS DATE) IS NOT NULL),
        lm AS (
            SELECT e.event_id, o.a, o.s, o.n, o.r, max_by(m.due, (m.exp, m.id)) AS due
            FROM events e JOIN m ON m.exp <= e.as_of
            JOIN production_orders o ON upper(trim(o.order_code)) = m.code
                                    AND m.exp >= o.d_order AND o.d_order <= e.as_of
            GROUP BY ALL)
        SELECT h.event_id, o.a, o.s, o.n,
               max(coalesce(lm.due, o.d_original)) AS d_plan_end_moved,
               min(coalesce(lm.due, o.d_original)) AS d_plan_end_moved_early,
               min(lm.due) AS d_move_early
        FROM (SELECT DISTINCT event_id, a, s, n FROM lm) h
        JOIN production_orders o ON o.a = h.a AND o.s IS NOT DISTINCT FROM h.s AND o.n = h.n
        LEFT JOIN lm ON lm.event_id = h.event_id AND lm.a = o.a AND lm.s IS NOT DISTINCT FROM o.s
                    AND lm.n = o.n AND lm.r = o.r
        GROUP BY ALL""")


def _has_table(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    rows = con.execute(
        "SELECT count(*) FROM duckdb_tables() WHERE table_name = ? "
        "UNION ALL SELECT count(*) FROM duckdb_views() WHERE view_name = ?",
        [name, name],
    ).fetchall()
    return sum(int(r[0]) for r in rows) > 0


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
def plan_end_sql(alias: str, cfg: EngineConfig, line: str = "latest") -> str:
    """A production order's planned completion as of the event (its `latest` line, as the
    reference, or its `earliest`), as SQL on a `po_head` alias joined with its `po_moved` row as
    `<alias>m` (`moved_join`); with NEED_DATE_MOVES=on, moved lines at Cyberplan's due."""
    col, moved = (
        ("d_plan_end", "d_plan_end_moved")
        if line == "latest"
        else ("d_plan_end_early", "d_plan_end_moved_early")
    )
    if cfg.need_date_moves == "on":
        return f"coalesce({alias}m.{moved}, {alias}.{col})"
    return f"{alias}.{col}"


# Step 6 · Production orders:
def moved_join(alias: str, event: str = "e") -> str:
    """LEFT JOIN of the `po_moved` row of a `po_head` alias for the event `event`, as
    `<alias>m`."""
    on = _same(f"{alias}m", alias)
    return f"LEFT JOIN po_moved {alias}m ON {alias}m.event_id = {event}.event_id AND {on}"


# Step 6 · Production orders:
def need_date_sql(alias: str, cfg: EngineConfig, line: str | None = None) -> str:
    """The need date of a production order's components, as SQL on a `po_head` alias (joined
    with `moved_join`): planned completion - 1 (the reference, parity) or, with
    NEED_DATE_BASIS=production_start, the order's planned start at creation (`d_start_plan`),
    completion - 1 where the order has none. The completion is the order's latest line, or with
    NEED_DATE_LINES=earliest its earliest (the components join on the order header, so their
    line is unknown); `line` forces one (the links carry both, for the uncertainty flag)."""
    end = plan_end_sql(alias, cfg, line or cfg.need_date_lines)
    if cfg.need_date_basis == "production_start":
        return f"coalesce({alias}.d_start_plan, {end} - 1)"
    return f"{end} - 1"


# Step 6 · Production orders:
def mrp_need_sql(alias: str) -> str:
    """The need date Cyberplan's latest move known by as_of implies (its earliest moved line - 1),
    as SQL on the `po_moved` join `<alias>m`; null without a move."""
    return f"{alias}m.d_move_early - 1"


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
        {moved}
        WHERE h.d_order <= e.as_of AND (h.t_completed IS NULL OR h.t_completed > e.as_of)
          AND (c.d_issued IS NULL OR c.d_issued > e.as_of)""".format(
    item=_eq("c.component=e.item"), order=_same("h", "c"), moved=moved_join("h")
)
"""The component lines of the event item that are open on as_of: order released, not completed,
line not fully issued. Level-1 demand takes those needed inside the window; the stock step
(`s05.stock.overdue_demand`) takes those needed before it. One text, so the two never drift.
Needs `po_head` and `po_moved`."""


# Step 6 · Production orders:
def _level_one(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """Component lines for the event item: order released at as_of, not fully issued at as_of,
    need date within [as_of - lookback, as_of + horizon]."""
    need = need_date_sql("h", cfg)
    early, late = need_date_sql("h", cfg, "earliest"), need_date_sql("h", cfg, "latest")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE dem1 AS
        SELECT e.event_id, 1 AS level, e.item AS need_item, c.a AS pa, c.s AS ps, c.n AS pn,
               sum(c.qty_required) AS qty_needed, min({need}) AS need_date,
               bool_or(c.d_first_issue IS NOT NULL AND c.d_first_issue <= e.as_of) AS partly_issued,
               min(c.d_needed) AS need_date_final,
               -- post-parity: the need date by the order's earliest and latest line (a
               -- several-line order), its line count, Cyberplan's moved need date by as_of
               min({early}) AS need_date_earliest, min({late}) AS need_date_latest,
               max(h.plan_lines)::INT AS plan_lines, min({mrp_need_sql("h")}) AS mrp_need_date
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
