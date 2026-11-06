# Step 6 · Production orders: BOM demand: open customer lines without a released production
#   order whose item's BOM (valid at as_of) contains the delayed item.
# Input -> output: item_master + bom_line + the customer lines in DuckDB -> temp tables art, bl,
#   wu, bom_links.
# Called by: steps/pipeline/build_links.py.
"""BOM where-used and BOM demand, ported from silver's `build_supply_demand_links.py`
(docs/silver/2026-10-30/pipeline). Item -> BOM, never BOM -> item:
`artico.ar_coddb -> movdis.md_coddb`, child = `movdis.md_codfigli`."""

import duckdb

from steps.shared.engine.schema import EngineConfig
from steps.shared.engine.sql import _eq, _same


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
