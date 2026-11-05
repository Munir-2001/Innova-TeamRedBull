# Step 6 · Production orders: finds every demand of the delayed item as of the email date:
#   production orders (pegging, as-built, BOM where-used), the levels above, the customer lines;
#   also the events (step 3) and the item's other open PO lines (step 5).
# Input -> output: contract tables in DuckDB -> events, supply_demand_links, other supply.
# Called by: shared/engine/run.py, shared/data/contract_data.py.
"""Reference engine, step 1: for each delay event, who needs the delayed item, as of the email date.

Port of silver's `build_supply_demand_links.py` (docs/silver/2026-10-30/pipeline), step by step,
plus the `other` supply query of `build_impact_v0.py`. Phase 0 = parity: where the reference does
something questionable it is kept and marked `# reference:` (post-parity list in
archive/docs/phase0-plan.md). The SQL runs on the contract connection
(`contract.reader.open_contract`): inputs are registered as views and every step is a temp table, so
the connection must belong to the engine. Only data known on `as_of` is read: orders created on or
before it, not completed / shipped / issued at it, Cyberplan exports on or before it. Truth columns
(`t_*`) are outputs for the backtest, never inputs. Codes are compared with upper(trim()) (contract
rule).
"""

import duckdb
import pyarrow as pa

from steps.shared.engine.schema import (
    EVENT_COLUMNS,
    LINK_COLUMNS,
    EngineConfig,
    arrow_schema,
)

Columns = tuple[tuple[str, pa.DataType], ...]
HEADER = ("a", "s", "n")  # production-order header: components join on it, not on the line `r`


def _eq(*pairs: str) -> str:
    """Join condition on codes: `upper(trim(l)) = upper(trim(r))` for every "l=r" pair."""
    parts = []
    for pair in pairs:
        left, right = pair.split("=")
        parts.append(f"upper(trim({left})) = upper(trim({right}))")
    return " AND ".join(parts)


def _same(left: str, right: str, cols: tuple[str, ...] = HEADER) -> str:
    return _eq(*(f"{left}.{c}={right}.{c}" for c in cols))


def _prod13(a: str, n: str) -> str:
    """The Cyberplan ERPDOC of a production order: 'H' + account + 8-digit number."""
    return f"'H' || upper(trim({a})) || lpad(upper(trim({n})), 8, '0')"


def _shape(table: pa.Table, columns: Columns) -> pa.Table:
    return table.select([c for c, _ in columns]).cast(arrow_schema(columns))


# ---- events ------------------------------------------------------------------------------------
# Step 3 · PO line:
def build_events(con: duckdb.DuckDBPyConnection) -> pa.Table:
    """The reference `events` table (+ the split fields `build_impact_v0.py` joins back in)."""
    sql = f"""
        SELECT row_number() OVER (ORDER BY d.sent_date, d.email_id, d.line_no, d.a, d.n, d.r)
                 AS event_id,
               d.email_id, d.line_no, d.sent_date AS as_of, d.event_type, d.event_scope,
               d.match_confidence, d.a, d.s, d.n, d.r, coalesce(d.item, p.item) AS item,
               d.po_supplier, d.qty_used, d.po_qty, d.d_original, d.new_date, d.date_kind,
               d.slip_days_vs_original, d.d_received AS t_po_received,
               x.qty_now, x.date_now, x.qty_later, x.date_later, x.split_status
        FROM delay_events d
        LEFT JOIN po_lines p ON {_same("p", "d", ("a", "s", "n", "r"))}
        LEFT JOIN (SELECT DISTINCT ON (email_id, line_no, a, s, n, r) * FROM delay_events) x
          ON x.email_id = d.email_id AND x.line_no = d.line_no
         AND {_same("x", "d", ("a", "s", "n", "r"))}
        ORDER BY event_id"""  # noqa: S608
    return _shape(con.sql(sql).to_arrow_table(), EVENT_COLUMNS)


# ---- production orders and their components, as of each event ----------------------------------
# Step 6 · Production orders:
def _po_head(con: duckdb.DuckDBPyConnection) -> None:
    # production order (a,s,n) -> first order line. reference: any_value(item) picks one line's
    # item when an order has several lines; d_plan_end is d_original (Cyberplan due at creation).
    con.execute("""
        CREATE OR REPLACE TEMP TABLE po_head AS
        SELECT a, s, n, arg_min(r, TRY_CAST(r AS INT)) AS r, any_value(item) AS item,
               any_value(order_code) AS prod_code,
               min(d_order) AS d_order, min(d_plan_start) AS d_plan_start,
               max(d_original) AS d_plan_end, max(d_completed) AS t_completed,
               bool_or(subcontracted) AS subcontracted, sum(qty) AS qty
        FROM production_orders GROUP BY a, s, n""")


# Step 6 · Production orders:
def _level_one(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """Component lines for the event item: order released at as_of, not fully issued at as_of,
    need date within [as_of - lookback, as_of + horizon]."""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE dem1 AS
        SELECT e.event_id, 1 AS level, e.item AS need_item, c.a AS pa, c.s AS ps, c.n AS pn,
               sum(c.qty_required) AS qty_needed, min(h.d_plan_end) - 1 AS need_date,
               bool_or(c.d_first_issue IS NOT NULL AND c.d_first_issue <= e.as_of) AS partly_issued,
               min(c.d_needed) AS need_date_final
        FROM events e
        JOIN production_components c ON {_eq("c.component=e.item")}
        JOIN po_head h ON {_same("h", "c")}
        WHERE h.d_order <= e.as_of AND (h.t_completed IS NULL OR h.t_completed > e.as_of)
          AND (c.d_issued IS NULL OR c.d_issued > e.as_of)
          AND h.d_plan_end - 1 BETWEEN e.as_of - {int(cfg.lookback_days)}
                                   AND e.as_of + {int(cfg.horizon_days)}
        GROUP BY ALL""")  # noqa: S608


# ---- customer link for a production order, as of as_of -----------------------------------------
# Step 7 · Customer orders:
def _pegging(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TEMP TABLE peg AS       -- Cyberplan pegging, first export date
        SELECT upper(left(trim(ERPDOC), 13)) AS prod13, upper(trim(CORDER)) AS corder,
               min(TRY_CAST(left(EXPDATE, 10) AS DATE)) AS exp_first
        FROM mrp_pegging
        WHERE ERPDOC LIKE 'H%' AND CORDER LIKE 'R%' GROUP BY 1, 2""")


# Step 7 · Customer orders:
def _customer_lines(con: duckdb.DuckDBPyConnection) -> None:
    # d_confirmed / d_due are final values (moved when production was late); d_original = first
    # promise, so the due date is coalesce(d_original, d_requested).
    con.execute("""
        CREATE OR REPLACE TEMP TABLE cl AS
        SELECT a AS ca, s AS cs, n AS cn, r AS cr, upper(trim(order_code)) AS ccode, customer,
               item AS citem, qty AS cqty, d_order AS c_order, d_requested, d_confirmed,
               coalesce(d_original, d_requested) AS c_due,
               d_shipped AS t_shipped, d_first_shipment AS t_first_shipment
        FROM customer_lines""")


# ---- climb sub-assemblies ----------------------------------------------------------------------
# Step 6 · Production orders:
def _climb(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """A production order without a customer link whose item is a component of another released
    production order -> that order's demand, one level up, as of as_of."""
    con.execute("CREATE OR REPLACE TEMP TABLE dem AS SELECT *, NULL::VARCHAR AS path FROM dem1")
    before, after = int(cfg.parent_window_before), int(cfg.parent_window_after)
    for lvl in range(2, int(cfg.levels) + 1):
        con.execute(f"""
            INSERT INTO dem
            SELECT d.event_id, {lvl}, h.item, c.a, c.s, c.n, sum(c.qty_required),
                   min(h2.d_plan_end) - 1,
                   bool_or(c.d_first_issue IS NOT NULL AND c.d_first_issue <= e.as_of),
                   min(c.d_needed), coalesce(d.path || '>', '') || h.item
            FROM dem d
            JOIN events e USING (event_id)
            JOIN po_head h ON {_eq("h.a=d.pa", "h.s=d.ps", "h.n=d.pn")}
            JOIN production_components c ON {_eq("c.component=h.item")}
            JOIN po_head h2 ON {_same("h2", "c")}
            WHERE d.level = {lvl - 1}
              AND NOT EXISTS (SELECT 1 FROM prod_to_customer t WHERE {_same("t", "h")})
              AND NOT EXISTS (SELECT 1 FROM peg WHERE peg.prod13 = {_prod13("h.a", "h.n")}
                              AND peg.exp_first <= e.as_of)
              AND h2.d_order <= e.as_of AND (h2.t_completed IS NULL OR h2.t_completed > e.as_of)
              AND (c.d_issued IS NULL OR c.d_issued > e.as_of)
              AND h2.d_plan_end - 1 BETWEEN coalesce(h.d_plan_end, d.need_date) - {before}
                                        AND coalesce(h.d_plan_end, d.need_date) + {after}
            GROUP BY ALL""")  # noqa: S608


# Step 7 · Customer orders:
def _prod_links(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE prod_links AS
        WITH d AS (SELECT d.*, h.r AS pr, h.item AS prod_item, h.prod_code, h.d_order AS p_order,
                          h.d_plan_start, h.d_plan_end, h.subcontracted, h.qty AS prod_qty,
                          h.t_completed, e.as_of
                   FROM dem d JOIN events e USING (event_id)
                   JOIN po_head h ON {_eq("h.a=d.pa", "h.s=d.ps", "h.n=d.pn")}),
        m AS (SELECT d.event_id, d.pa, d.ps, d.pn, d.level, cl.ca, cl.cs, cl.cn, cl.cr
              FROM d JOIN peg ON peg.prod13 = {_prod13("d.pa", "d.pn")} AND peg.exp_first <= d.as_of
              JOIN cl ON cl.ccode = peg.corder),
        b AS (SELECT d.event_id, d.pa, d.ps, d.pn, d.level,
                     t.ic_a AS ca, t.s AS cs, t.ic_n AS cn, t.ic_r AS cr
              FROM d JOIN prod_to_customer t ON {_eq("t.a=d.pa", "t.s=d.ps", "t.n=d.pn")})
        SELECT d.*, 'as_built' AS demand_source,
               coalesce(m.ca, b.ca) AS ca, coalesce(m.cn, b.cn) AS cn, coalesce(m.cr, b.cr) AS cr,
               CASE WHEN m.ca IS NOT NULL THEN 'mrp' WHEN b.ca IS NOT NULL THEN 'as_built'
                    ELSE 'none' END AS customer_link_source,
               (m.ca IS NOT NULL AND b.ca IS NOT NULL AND (m.ca, m.cn, m.cr) = (b.ca, b.cn, b.cr))
                 AS mrp_agrees_as_built,
               (m.ca IS NOT NULL AND b.ca IS NOT NULL) AS both_links
        FROM d
        LEFT JOIN m ON m.event_id = d.event_id AND m.pa = d.pa AND m.ps = d.ps AND m.pn = d.pn
                   AND m.level = d.level
        LEFT JOIN b ON b.event_id = d.event_id AND b.pa = d.pa AND b.ps = d.ps AND b.pn = d.pn
                   AND b.level = d.level""")  # noqa: S608


# ---- BOM demand --------------------------------------------------------------------------------
# Step 6 · Production orders:
def _bom_tables(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TEMP TABLE art AS
        SELECT upper(trim(ar_codart)) AS item,
               nullif(nullif(upper(trim(ar_coddb)), 'NULL'), '') AS bom
        FROM item_master""")
    con.execute("""
        CREATE OR REPLACE TEMP TABLE bl AS
        SELECT upper(trim(md_coddb)) AS bom, upper(trim(md_codfigli)) AS child,
               TRY_CAST(md_quant AS DOUBLE) AS qty_per,
               TRY_CAST(left(md_dtinval, 10) AS DATE) AS d_in,
               TRY_CAST(left(md_dtfival, 10) AS DATE) AS d_fi
        FROM bom_line""")


# Step 6 · Production orders:
def _where_used(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """Where-used from each event item upwards (valid at as_of), qty per top item.
    reference: every BOM is climbed through, the phantom flag (db_fantasma) is not read."""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE wu AS
        WITH RECURSIVE w AS (
          SELECT e.event_id, e.as_of, upper(trim(e.item)) AS child, a.item AS parent,
                 bl.qty_per AS qty, 1 AS lvl
          FROM events e JOIN bl ON bl.child = upper(trim(e.item))
                                AND bl.d_in <= e.as_of AND e.as_of < bl.d_fi
          JOIN art a ON a.bom = bl.bom
          UNION ALL
          SELECT w.event_id, w.as_of, w.parent, a.item, w.qty * bl.qty_per, w.lvl + 1
          FROM w JOIN bl ON bl.child = w.parent AND bl.d_in <= w.as_of AND w.as_of < bl.d_fi
          JOIN art a ON a.bom = bl.bom
          WHERE w.lvl < {int(cfg.bom_max_levels)})
        SELECT event_id, parent AS top_item, min(lvl) AS lvl, max(qty) AS qty_per_top
        FROM w GROUP BY 1, 2""")  # noqa: S608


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


# Step 6 · Production orders:
def _bom_links(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """Open customer lines without a released production order, whose item's BOM contains the
    event item."""
    window = int(cfg.horizon_days) + int(cfg.bom_due_extra_days)
    lead_time = int(cfg.bom_lead_time_default)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE bom_links AS
        SELECT wu.event_id, wu.lvl AS level, e.item AS need_item, cl.ca, cl.cn, cl.cr,
               wu.qty_per_top * cl.cqty AS qty_needed,
               cl.c_due - CAST(coalesce(p.lt, {lead_time}) AS INT) AS need_date,
               'bom' AS demand_source
        FROM wu JOIN events e USING (event_id)
        JOIN cl ON upper(trim(cl.citem)) = wu.top_item
        LEFT JOIN prodlt p ON p.event_id = wu.event_id AND {_eq("p.item=cl.citem")}
        WHERE cl.c_order <= e.as_of AND (cl.t_shipped IS NULL OR cl.t_shipped > e.as_of)
          AND cl.c_due BETWEEN e.as_of AND e.as_of + {window}
          AND NOT EXISTS (SELECT 1 FROM prod_to_customer t
                          JOIN po_head h ON {_same("h", "t")}
                          WHERE {_eq("t.ic_a=cl.ca", "t.ic_n=cl.cn", "t.ic_r=cl.cr")}
                            AND h.d_order <= e.as_of)""")  # noqa: S608


# ---- one links table ---------------------------------------------------------------------------
# Step 7 · Customer orders:
def _links(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE links_t AS
        SELECT x.event_id, e.as_of, e.item AS delayed_item, x.level, x.need_item, x.demand_source,
               x.pa, x.ps, x.pn, x.pr, x.prod_code, x.prod_item, x.prod_qty, x.p_order,
               x.d_plan_start, x.d_plan_end, x.subcontracted, x.qty_needed, x.need_date,
               x.need_date_final, x.partly_issued, x.path,
               x.ca, x.cn, x.cr, cl.customer, cl.citem AS customer_item, cl.cqty AS customer_qty,
               cl.d_requested, cl.d_confirmed, cl.c_due AS customer_due, x.customer_link_source,
               x.mrp_agrees_as_built, x.both_links,
               CASE WHEN x.demand_source = 'bom' THEN 'low'
                    WHEN x.customer_link_source = 'mrp' AND x.level = 1 THEN 'high'
                    WHEN x.customer_link_source IN ('mrp', 'as_built') THEN 'medium'
                    ELSE 'low' END AS confidence,
               -- truth for the backtest only (never used as input)
               x.t_completed AS t_prod_completed, cl.t_shipped AS t_customer_shipped,
               (x.need_date < e.new_date) AS need_before_new_date
        FROM (SELECT event_id, level, need_item, demand_source, pa, ps, pn, pr, prod_code,
                     prod_item, prod_qty, p_order, d_plan_start, d_plan_end, subcontracted,
                     qty_needed, need_date, need_date_final, partly_issued, path, t_completed,
                     ca, cn, cr, customer_link_source, mrp_agrees_as_built, both_links
              FROM prod_links
              UNION ALL BY NAME
              SELECT event_id, level, need_item, demand_source, ca, cn, cr, qty_needed, need_date,
                     'bom' AS customer_link_source FROM bom_links) x
        JOIN events e USING (event_id)
        LEFT JOIN cl ON {_eq("cl.ca=x.ca", "cl.cn=x.cn", "cl.cr=x.cr")}""")  # noqa: S608
    # A customer line already shipped on as_of is not hurt any more (known at as_of, so not a
    # leak): keep the production-order demand, drop the customer link.
    con.execute("""
        UPDATE links_t SET customer_link_source = 'already_shipped', confidence = 'low'
        WHERE t_customer_shipped IS NOT NULL AND t_customer_shipped <= as_of""")


# Step 6 · Production orders:
def build_links(
    con: duckdb.DuckDBPyConnection, events: pa.Table, cfg: EngineConfig | None = None
) -> pa.Table:
    """One row per event x affected demand (production order at some level, or BOM demand)."""
    cfg = cfg or EngineConfig()
    con.register("events", events)
    _po_head(con)
    _level_one(con, cfg)
    _pegging(con)
    _customer_lines(con)
    _climb(con, cfg)
    _prod_links(con)
    _bom_tables(con)
    _where_used(con, cfg)
    _prod_lead_time(con)
    _bom_links(con, cfg)
    _links(con)
    return _shape(con.sql("SELECT * FROM links_t ORDER BY ALL").to_arrow_table(), LINK_COLUMNS)


# ---- other supply (build_impact_v0.py) ---------------------------------------------------------
OTHER_SUPPLY_COLUMNS: Columns = (
    ("event_id", pa.int64()),
    ("arr", pa.date32()),
    ("qty", pa.float64()),
)
_KNOWN_RECEIPT = "CASE WHEN p.d_received <= e.as_of THEN coalesce(p.qty_received, 0) ELSE 0 END"
"""Received qty known at as_of: the export's cumulative receipt, once its last receipt is in."""


# Step 5 · Stock and other supply:
def other_supply(con: duckdb.DuckDBPyConnection, events: pa.Table) -> pa.Table:
    """Open PO lines for the event item at as_of, other than the delayed line, at their original
    date, for their open qty (post-parity fix, docs/reference/post-parity/open-qty.md).

    Receipts follow the ContractData rule: `qty_received` (and `closed_flag`) are known only once
    the last receipt `d_received` is on or before as_of. So a line whose last receipt is after
    as_of, or that has none, supplies its full qty; a line received by as_of supplies
    `qty - qty_received` while it is short and not closed (`closed_flag <> 'S'`), and drops out
    once fully received or closed. The reference multiplied the receipt by 0 and dropped every
    line received by as_of, short or not."""
    con.register("events", events)
    sql = f"""
        SELECT e.event_id, p.d_original AS arr, p.qty - {_KNOWN_RECEIPT} AS qty
        FROM events e JOIN po_lines p ON {_eq("p.item=e.item")}
        WHERE p.d_order <= e.as_of
          AND (p.d_received IS NULL OR p.d_received > e.as_of
               OR (coalesce(upper(trim(p.closed_flag)), '') <> 'S'
                   AND coalesce(p.qty_received, 0) < p.qty))
          AND NOT ({_same("p", "e", ("a", "s", "n", "r"))})
        ORDER BY ALL"""  # noqa: S608
    return _shape(con.sql(sql).to_arrow_table(), OTHER_SUPPLY_COLUMNS)


# ---- event summary and checks ------------------------------------------------------------------
_EVENT_SUMMARY_SQL = """
    SELECT e.event_id, e.as_of, e.item, e.new_date, e.slip_days_vs_original,
           count(DISTINCT (l.pa, l.pn)) FILTER (WHERE l.demand_source = 'as_built') AS prod_orders,
           count(DISTINCT (l.ca, l.cn, l.cr)) FILTER (WHERE l.ca IS NOT NULL
                 AND l.customer_link_source <> 'already_shipped') AS customer_lines,
           count(DISTINCT (l.pa, l.pn)) FILTER (WHERE l.demand_source = 'as_built'
                 AND l.need_before_new_date) AS prod_orders_before_new_date,
           count(DISTINCT (l.ca, l.cn, l.cr)) FILTER (WHERE l.ca IS NOT NULL
                 AND l.need_before_new_date AND l.customer_link_source <> 'already_shipped')
             AS customer_lines_before_new_date,
           count(DISTINCT l.customer) AS customers,
           count(*) FILTER (WHERE l.demand_source = 'bom') AS bom_demands,
           min(l.need_date) AS earliest_need, min(l.customer_due) AS earliest_customer_due,
           count(*) FILTER (WHERE l.need_date < e.new_date) AS needs_before_new_date,
           max(l.level) AS max_level
    FROM events e LEFT JOIN links l USING (event_id) GROUP BY ALL ORDER BY e.event_id"""


def event_summary(con: duckdb.DuckDBPyConnection, events: pa.Table, links: pa.Table) -> pa.Table:
    """Per event: production orders / customer lines affected, earliest need and due date."""
    con.register("events", events)
    con.register("links", links)
    return con.sql(_EVENT_SUMMARY_SQL).to_arrow_table()


def link_checks(
    con: duckdb.DuckDBPyConnection, events: pa.Table, links: pa.Table
) -> list[tuple[str, object]]:
    """The reference's `checks`: coverage, source mix, MRP vs as-built agreement, leak checks.
    Names and values as the script prints them (counts and quantiles only, never names)."""
    con.register("events", events)
    con.register("links", links)
    con.execute(f"CREATE OR REPLACE TEMP TABLE event_summary AS {_EVENT_SUMMARY_SQL}")  # noqa: S608

    def q(sql: str) -> list[tuple[object, ...]]:
        return con.execute(sql).fetchall()

    return [
        ("events", q("SELECT count(*) FROM events")[0][0]),
        (
            "links rows / events with any link",
            q("SELECT count(*), count(DISTINCT event_id) FROM links")[0],
        ),
        (
            "events with >=1 production order / >=1 customer line",
            q(
                "SELECT count(*) FILTER (WHERE prod_orders > 0), "
                "count(*) FILTER (WHERE customer_lines > 0) FROM event_summary"
            )[0],
        ),
        (
            "events with a need before the new date (potential shortage, stock unknown)",
            q("SELECT count(*) FILTER (WHERE needs_before_new_date > 0) FROM event_summary")[0][0],
        ),
        (
            "prod orders per event p50/p90/max",
            q(
                "SELECT quantile_cont(prod_orders, 0.5), quantile_cont(prod_orders, 0.9), "
                "max(prod_orders) FROM event_summary"
            )[0],
        ),
        (
            "customer lines per event p50/p90/max",
            q(
                "SELECT quantile_cont(customer_lines, 0.5), quantile_cont(customer_lines, 0.9), "
                "max(customer_lines) FROM event_summary"
            )[0],
        ),
        (
            "links by demand_source / customer_link_source",
            q(
                "SELECT demand_source, customer_link_source, count(*) FROM links "
                "GROUP BY 1, 2 ORDER BY 3 DESC"
            ),
        ),
        ("links by level", q("SELECT level, count(*) FROM links GROUP BY 1 ORDER BY 1")),
        (
            "MRP vs as-built agreement where both exist",
            q(
                "SELECT count(*) FILTER (WHERE both_links), "
                "count(*) FILTER (WHERE mrp_agrees_as_built) FROM links"
            )[0],
        ),
        (
            "leak check: production orders created after as_of (must be 0)",
            q("SELECT count(*) FROM links WHERE p_order > as_of")[0][0],
        ),
        (
            "leak check: completed/shipped before as_of (must be 0)",
            q(
                "SELECT count(*) FROM links WHERE t_prod_completed <= as_of "
                "OR (t_customer_shipped <= as_of AND customer_link_source <> 'already_shipped')"
            )[0][0],
        ),
        (
            "prod orders / customer lines needing the item BEFORE the new date, "
            "per event p50/p90/max",
            q(
                "SELECT quantile_cont(prod_orders_before_new_date, 0.5), "
                "quantile_cont(prod_orders_before_new_date, 0.9), "
                "max(prod_orders_before_new_date), "
                "quantile_cont(customer_lines_before_new_date, 0.5), "
                "quantile_cont(customer_lines_before_new_date, 0.9), "
                "max(customer_lines_before_new_date) FROM event_summary"
            )[0],
        ),
        ("confidence", q("SELECT confidence, count(*) FROM links GROUP BY 1 ORDER BY 2 DESC")),
        # Not in the reference: where two allocated demands share a need date, the allocation
        # order (and so the cover dates) depends on the tie-break; the report shows how many
        # events could differ from the reference for that reason.
        (
            "events with tied need dates among level-1/bom demands",
            q(
                "SELECT count(DISTINCT event_id) FROM ("
                "SELECT event_id, need_date FROM links "
                "WHERE (level = 1 OR demand_source = 'bom') AND need_date IS NOT NULL "
                "GROUP BY 1, 2 HAVING count(*) >= 2)"
            )[0][0],
        ),
    ]
