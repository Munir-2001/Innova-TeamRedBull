# Step 7 · Customer orders: the customer line each hit production order serves, as of the email
#   date: Cyberplan pegging exported by then, else the as-built link; the climb through
#   sub-assemblies without a customer link; and the one links table with the customer columns.
# Input -> output: mrp_pegging + customer_lines + prod_to_customer + the demand temp tables in
#   DuckDB -> temp tables peg, cl, dem, prod_links, links_t.
# Called by: steps/pipeline/build_links.py.
"""Customer links, ported from silver's `build_supply_demand_links.py`
(docs/silver/2026-10-30/pipeline). Priority: pegging exported on or before as_of (no hindsight),
then as-built. Truth columns (`t_*`) are outputs for the backtest, never inputs."""

import duckdb

from steps.s06_production_orders.demand import (
    moved_join,
    mrp_need_sql,
    need_date_sql,
    plan_end_sql,
)
from steps.shared.engine.schema import EngineConfig
from steps.shared.engine.sql import _eq, _prod13, _same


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
               d_shipped AS t_shipped, d_first_shipment AS t_first_shipment,
               line_value AS cvalue  -- post-parity: value of the delay (s09_proposal.value)
        FROM customer_lines""")


# ---- climb sub-assemblies ----------------------------------------------------------------------
# Step 6 · Production orders:
def _climb(con: duckdb.DuckDBPyConnection, cfg: EngineConfig) -> None:
    """A production order without a customer link whose item is a component of another released
    production order -> that order's demand, one level up, as of as_of."""
    con.execute("CREATE OR REPLACE TEMP TABLE dem AS SELECT *, NULL::VARCHAR AS path FROM dem1")
    before, after = int(cfg.parent_window_before), int(cfg.parent_window_after)
    need = need_date_sql("h2", cfg)
    early, late = need_date_sql("h2", cfg, "earliest"), need_date_sql("h2", cfg, "latest")
    child_end = plan_end_sql("h", cfg)
    for lvl in range(2, int(cfg.levels) + 1):
        con.execute(f"""
            INSERT INTO dem
            SELECT d.event_id, {lvl}, h.item, c.a, c.s, c.n, sum(c.qty_required),
                   min({need}),
                   bool_or(c.d_first_issue IS NOT NULL AND c.d_first_issue <= e.as_of),
                   min(c.d_needed), min({early}), min({late}), max(h2.plan_lines)::INT,
                   min({mrp_need_sql("h2")}), coalesce(d.path || '>', '') || h.item
            FROM dem d
            JOIN events e USING (event_id)
            JOIN po_head h ON {_eq("h.a=d.pa", "h.s=d.ps", "h.n=d.pn")}
            {moved_join("h")}
            JOIN production_components c ON {_eq("c.component=h.item")}
            JOIN po_head h2 ON {_same("h2", "c")}
            {moved_join("h2")}
            WHERE d.level = {lvl - 1}
              AND NOT EXISTS (SELECT 1 FROM prod_to_customer t WHERE {_same("t", "h")})
              AND NOT EXISTS (SELECT 1 FROM peg WHERE peg.prod13 = {_prod13("h.a", "h.n")}
                              AND peg.exp_first <= e.as_of)
              AND h2.d_order <= e.as_of AND (h2.t_completed IS NULL OR h2.t_completed > e.as_of)
              AND (c.d_issued IS NULL OR c.d_issued > e.as_of)
              AND {need} BETWEEN coalesce({child_end}, d.need_date) - {before}
                                        AND coalesce({child_end}, d.need_date) + {after}
            GROUP BY ALL""")  # noqa: S608


# Step 7 · Customer orders:
def _prod_links(con: duckdb.DuckDBPyConnection, cfg: EngineConfig | None = None) -> None:
    # post-parity: with NEED_DATE_MOVES=on the planned completion is the moved one (`po_moved`)
    plan_end = plan_end_sql("h", cfg or EngineConfig())
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE prod_links AS
        WITH d AS (SELECT d.*, h.r AS pr, h.item AS prod_item, h.prod_code, h.d_order AS p_order,
                          h.d_plan_start, {plan_end} AS d_plan_end, h.subcontracted,
                          h.qty AS prod_qty, h.t_completed, e.as_of
                   FROM dem d JOIN events e USING (event_id)
                   JOIN po_head h ON {_eq("h.a=d.pa", "h.s=d.ps", "h.n=d.pn")}
                   {moved_join("h")}),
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
               (x.need_date < e.new_date) AS need_before_new_date,
               cl.cvalue AS customer_line_value,
               x.need_date_earliest, x.need_date_latest, x.plan_lines, x.mrp_need_date
        FROM (SELECT event_id, level, need_item, demand_source, pa, ps, pn, pr, prod_code,
                     prod_item, prod_qty, p_order, d_plan_start, d_plan_end, subcontracted,
                     qty_needed, need_date, need_date_final, partly_issued, path, t_completed,
                     ca, cn, cr, customer_link_source, mrp_agrees_as_built, both_links,
                     need_date_earliest, need_date_latest, plan_lines, mrp_need_date
              FROM prod_links
              UNION ALL BY NAME
              SELECT event_id, level, need_item, demand_source, ca, cn, cr, qty_needed, need_date,
                     'bom' AS customer_link_source, need_date AS need_date_earliest,
                     need_date AS need_date_latest, NULL::INT AS plan_lines,
                     NULL::DATE AS mrp_need_date FROM bom_links) x
        JOIN events e USING (event_id)
        LEFT JOIN cl ON {_eq("cl.ca=x.ca", "cl.cn=x.cn", "cl.cr=x.cr")}""")  # noqa: S608
    # A customer line already shipped on as_of is not hurt any more (known at as_of, so not a
    # leak): keep the production-order demand, drop the customer link.
    con.execute("""
        UPDATE links_t SET customer_link_source = 'already_shipped', confidence = 'low'
        WHERE t_customer_shipped IS NOT NULL AND t_customer_shipped <= as_of""")
