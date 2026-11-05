"""Real-scale synthetic contract package (`seed-synthetic --scale real`), for performance work.

`factor = 1.0` gives about the size of Innova's real export (two years, 2024–2025): 4.3M
production components, 93k PO lines, 93k production orders, 131k customer lines, 1,150 delay
events and ~1,800 risk-scored lines per Monday in both score sets. Smaller factors keep the same
ratios (tests use a tiny one). Built with DuckDB SQL in one in-memory connection
(`chain_scale_sql`), written as the contract tables with the contract's Arrow schemas, plus the
manifest (`synthetic: true`). No named cases: the small package (`chain_writer`) stays the one the
engine tests rely on. All codes are invented; no names at all.
"""

import json
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from innova_agent.fixtures import chain_scale_sql as q
from innova_agent.fixtures.chain_tables import APPROVERS, TIME_TERMS
from innova_agent.fixtures.chain_writer import _guard
from steps.shared.contract import schema as cs

REAL = {  # row targets at factor 1.0 (the real export's size)
    "customer_lines": 131_000,
    "production_orders": 93_000,
    "po_lines": 93_000,
    "delay_events": 1_150,
    "risk_per_week": 1_800,
}
MASTER = {  # master data at factor 1.0, with a floor so tiny factors still have a chain
    "suppliers": (600, 10),
    "customers": (3_000, 10),
    "components": (9_000, 60),
    "products": (2_000, 10),
    "subs": (500, 3),
    "kits": (150, 2),
}
SUB_ORDER_SHARE = 0.097  # production orders for sub-assemblies (no customer line)
MTO_SHARE = 0.67  # customer lines made to order (the rest ship from stock: BOM demand)
PRODUCT_BOM_LINES = (40, 56)  # components per product BOM (≈ 46 issued lines per order)
STOCK_ITEMS, STOCK_HORIZON = (1_000, 20), 35


@dataclass(frozen=True)
class ScaleConfig:
    seed: int = 7
    factor: float = 1.0
    start: date = date(2024, 1, 2)
    export_date: date = date(2025, 12, 31)
    anchor: date = date(2025, 6, 16)  # the busy day: `busy_events` delays are sent on it
    honest_from: date = date(2025, 4, 1)
    busy_events: int = 15

    def busy_count(self, n_events: int) -> int:
        """Events sent on the anchor day: `busy_events`, at most a quarter of all events."""
        return min(self.busy_events, max(2, n_events // 4))

    def counts(self) -> dict[str, int]:
        f = self.factor
        out = {name: max(int(round(big * f)), floor) for name, (big, floor) in MASTER.items()}
        orders = max(int(round(REAL["production_orders"] * f)), 20)
        out["sub_orders"] = max(int(round(orders * SUB_ORDER_SHARE)), 2)
        out["customer_lines"] = max(int(round(REAL["customer_lines"] * f)), 30)
        out["po_lines"] = max(int(round(REAL["po_lines"] * f)), 20)
        out["delay_events"] = max(int(round(REAL["delay_events"] * f)), 5)
        out["risk_per_week"] = max(int(round(REAL["risk_per_week"] * f)), 10)
        out["stock_items"] = max(int(round(STOCK_ITEMS[0] * f)), STOCK_ITEMS[1])
        return out


def _ts(expr: str) -> str:
    return q.ts(expr)


TABLE_SQL: dict[str, str] = {
    cs.PO_LINES.name: """
        SELECT 'O' || a || lpad(n, 8, '0') || ' /' || r AS order_code, a, s, n, r, supplier,
               left(supplier, 4) AS supplier_group, item, '1' AS warehouse, qty, 1.0 AS price,
               qty AS line_value, CASE WHEN received IS NULL THEN 'C' ELSE 'S' END AS closed_flag,
               d_order, d_original, coalesce(received, d_original) AS d_due,
               received AS d_first_receipt, received AS d_received,
               CASE WHEN received IS NOT NULL THEN 1 END AS n_receipts,
               CASE WHEN received IS NOT NULL THEN qty END AS qty_received,
               d_original - d_order AS lt_planned_days, received - d_order AS lt_actual_days,
               received - d_original AS days_late_vs_original,
               CASE WHEN received IS NOT NULL THEN 0 END AS days_late_vs_due,
               received IS NOT NULL AS received,
               received - d_original > 7 AS late_vs_original,
               CASE WHEN received IS NOT NULL THEN FALSE END AS late_vs_due,
               coalesce(received, d_original) <> d_original AS date_changed,
               coalesce(received, d_original) > d_original AS date_pushed_out,
               coalesce(received, d_original) - d_original AS days_moved,
               FALSE AS partial_delivery,
               CASE WHEN received IS NOT NULL THEN FALSE END AS short_quantity
        FROM pol ORDER BY id""",
    cs.PRODUCTION_ORDERS.name: """
        SELECT 'H' || p.a || lpad(p.n, 8, '0') || ' /' || p.r AS order_code, p.a, p.s, p.n, p.r,
               CASE WHEN p.s = 'C' THEN '20000001' ELSE '19010001' END AS account,
               p.s = 'C' AS subcontracted, p.item, '1' AS warehouse, p.qty,
               CASE WHEN d.completed IS NULL THEN 'C' ELSE 'S' END AS closed_flag,
               p.d_order, p.d_order AS d_plan_start, p.d_order AS d_plan_end, p.due AS d_original,
               coalesce(d.completed, p.due) AS d_due, d.completed AS d_first_receipt,
               d.completed AS d_completed,
               CASE WHEN d.completed IS NOT NULL THEN p.qty END AS qty_produced,
               d.completed - p.due AS days_late_vs_original,
               CASE WHEN d.completed IS NOT NULL THEN 0 END AS days_late_vs_due,
               d.completed - p.due > 7 AS late_vs_original,
               d.completed IS NOT NULL AND d.completed <> p.due AS date_changed
        FROM prod p JOIN done d USING (k) ORDER BY p.k""",
    cs.PRODUCTION_COMPONENTS.name: """
        WITH x AS (SELECT d.*, s.received, p.a, p.s, p.n FROM dem d JOIN prod p USING (k)
                   LEFT JOIN dem_sup s USING (k, seq)),
        y AS (SELECT *, CASE WHEN received IS NOT NULL THEN greatest(d_needed, received) END
                          AS issued FROM x)
        SELECT a, s, n, (100 + 10 * seq)::VARCHAR AS r, 'H' || a || lpad(n, 8, '0')
                 AS production_order, component, qty AS qty_required, d_needed,
               issued AS d_first_issue, issued AS d_issued,
               CASE WHEN issued IS NOT NULL THEN qty END AS qty_issued,
               issued - d_needed AS days_issue_vs_needed
        FROM y ORDER BY k, seq""",
    cs.CUSTOMER_LINES.name: """
        WITH x AS (SELECT c.*, coalesce(c.d_confirmed, c.d_requested) AS orig,
                          CASE WHEN c.mto THEN add_wd(d.completed, 2)
                               ELSE coalesce(c.d_confirmed, c.d_requested)
                                    + ri('shs', c.i, -2, 3) END AS ship
                   FROM cl c LEFT JOIN prod p ON p.cl_i = c.i LEFT JOIN done d ON d.k = p.k),
        y AS (SELECT *, CASE WHEN ship <= DATE '{export}' THEN ship END AS shipped FROM x)
        SELECT 'R' || a || lpad(n, 8, '0') || ' /' || r AS order_code, a, s, n, r, customer,
               item, '1' AS warehouse, qty, 1.0 AS price, qty AS line_value,
               CASE WHEN shipped IS NULL THEN 'C' ELSE 'S' END AS closed_flag, d_order,
               d_requested, d_confirmed, orig AS d_original, coalesce(shipped, orig) AS d_due,
               shipped AS d_first_shipment, shipped AS d_shipped,
               CASE WHEN shipped IS NOT NULL THEN 1 END AS n_shipments,
               CASE WHEN shipped IS NOT NULL THEN qty END AS qty_shipped,
               shipped - d_requested AS days_late_vs_requested,
               shipped - d_confirmed AS days_late_vs_confirmed,
               shipped - orig AS days_late_vs_original,
               shipped - coalesce(shipped, orig) AS days_late_vs_due,
               d_confirmed - d_requested AS confirmed_minus_requested,
               shipped IS NOT NULL AS shipped, shipped - d_requested > 7 AS late_vs_requested,
               shipped - d_confirmed > 7 AS late_vs_confirmed,
               coalesce(shipped, orig) <> orig AS date_changed,
               coalesce(shipped, orig) > orig AS date_pushed_out, FALSE AS partial_delivery
        FROM y ORDER BY i""",
    cs.PROD_TO_CUSTOMER.name: """
        SELECT p.a, p.s, p.n, p.r, 'R' AS ic_type, c.a AS ic_a, c.n AS ic_n, c.r AS ic_r
        FROM prod p JOIN cl c ON c.i = p.cl_i ORDER BY p.k""",
    cs.SUPPLIER_ITEM_LEADTIMES.name: """
        SELECT supplier, item, count(*) AS received_lines,
               median(d_original - d_order)::DOUBLE AS median_lt_planned,
               median(received - d_order)::DOUBLE AS median_lt_actual,
               quantile_disc(received - d_order, 0.8)::DOUBLE AS p80_lt_actual,
               (median(received - d_order) - median(d_original - d_order))::DOUBLE AS lt_gap_days,
               round(100.0 * avg((received - d_original > 7)::INT), 1) AS pct_late
        FROM pol WHERE received IS NOT NULL GROUP BY ALL HAVING count(*) >= 3 ORDER BY ALL""",
    cs.MRP_PEGGING.name: f"""
        SELECT p.k::VARCHAR AS ID, 'H' || p.a || lpad(p.n, 8, '0') AS ERPDOC,
               coalesce('R' || c.a || lpad(c.n, 8, '0') || ' /' || c.r, 'NULL') AS CORDER,
               p.item AS ITEM_CODE, 'M' AS M_B, printf('%.4f', p.qty) AS QTY,
               {_ts("p.start")} AS STDATE, {_ts("p.due")} AS DUEDATE, {_ts("p.d_order")} AS EXPDATE
        FROM prod p LEFT JOIN cl c ON c.i = p.cl_i ORDER BY p.k""",
    cs.MRP_MOVES.name: f"""
        SELECT row_number() OVER (ORDER BY p.k)::VARCHAR AS ID,
               'H' || p.a || lpad(p.n, 8, '0') || ' /' || p.r AS CODE,
               coalesce('R' || c.a || lpad(c.n, 8, '0') || ' /' || c.r, 'NULL') AS CORDER,
               p.item AS ITEM_CODE, printf('%.4f', p.qty) AS QTY, {_ts("p.start")} AS STDATE,
               {_ts("d.completed")} AS DUEDATE,
               {_ts("greatest(p.d_order, d.completed - 5)")} AS EXPDATE
        FROM prod p JOIN done d USING (k) LEFT JOIN cl c ON c.i = p.cl_i
        WHERE d.completed > p.due ORDER BY p.k""",
    cs.ITEM_MASTER.name: f"""
        WITH i AS (SELECT item, supplier, NULL AS bom, NULL AS kind, NULL AS k FROM comp
                   UNION ALL SELECT item, NULL, item, kind, i FROM made)
        SELECT item AS ar_codart, coalesce(bom, 'NULL') AS ar_coddb, '0' AS ar_tipo,
               CASE WHEN supplier IS NULL THEN 'M' ELSE 'B' END AS ar_makebuy,
               coalesce(supplier, '0') AS ar_forn, '0' AS ar_forn2,
               list_extract({list(APPROVERS)!r}, 1 + (row_number() OVER (ORDER BY item) - 1)
                            % {len(APPROVERS)}) AS ar_codappr,
               'NR' AS ar_unmis,
               -- product family (#7): kits / subs KT (no T2 row), products mostly HP, 1 in 10
               -- AH and 1 in 20 CH (the slower families of time_terms)
               CASE WHEN kind IS NULL THEN NULL WHEN kind <> 'product' THEN 'KT'
                    WHEN k % 20 = 7 THEN 'CH' WHEN k % 10 = 3 THEN 'AH' ELSE 'HP' END
                 AS ar_famprod
        FROM i ORDER BY item""",
    cs.BOM_HEADER.name: """
        SELECT item AS db_coddb, CASE WHEN kind = 'sub' THEN 'N' ELSE 'S' END AS db_fantasma,
               '000' AS db_verscorr FROM made ORDER BY item""",
    cs.BOM_LINE.name: """
        SELECT bom AS md_coddb,
               row_number() OVER (PARTITION BY bom ORDER BY riga, child)::VARCHAR AS md_riga,
               child AS md_codfigli, printf('%.9f', qty) AS md_quant, 'NR' AS md_unmis,
               '0.000000000' AS md_sfrido, '1900-01-01 00:00:00.000' AS md_dtinval,
               '2999-12-31 00:00:00.000' AS md_dtfival, '0' AS md_ritardo
        FROM bom ORDER BY bom, riga, child""",
    cs.STOCK_PROJECTION.name: "SELECT * FROM stk ORDER BY snapshot_on, item, day",
    cs.RISK_SCORES.name: """
        SELECT as_of, a, s, n, r, p_late, expected_slip_days, top_reasons, scored_by,
               model_version FROM risk ORDER BY as_of, scored_by, id""",
    cs.DELAY_EVENTS.name: q.EVENT_SQL,
    # every 6th account unknown, as the small package; 1901 domestic -> it, else en
    cs.SUPPLIER_PROFILE.name: """
        WITH s AS (SELECT DISTINCT supplier FROM comp WHERE supplier IS NOT NULL)
        SELECT supplier, CASE WHEN left(supplier, 4) = '1901' THEN 'it' ELSE 'en' END AS language
        FROM s QUALIFY row_number() OVER (ORDER BY supplier) % 6 <> 0 ORDER BY supplier""",
    # the small package's terms (#7); no email_bodies at real scale (optional, absent)
    cs.TIME_TERMS.name: "SELECT * FROM (VALUES "
    + ", ".join(f"('{f}', {med}, {p80}, {n})" for f, med, p80, n in TIME_TERMS)
    + ") t(family, t2_median_days, t2_p80_days, n_links) ORDER BY family",
}


def build(con: duckdb.DuckDBPyConnection, cfg: ScaleConfig) -> int:
    """Run every step on `con`; returns the bucket (days) the PO lines were grouped by."""
    n = cfg.counts()
    q.setup(con, cfg.seed)
    q.master(con, n, PRODUCT_BOM_LINES)
    q.demand(con, n, cfg.start, cfg.export_date, MTO_SHARE)
    bucket = q.pick_bucket(con, cfg.start, n["po_lines"])
    q.supply(con, cfg.start, cfg.export_date, bucket)
    busy = cfg.busy_count(n["delay_events"])
    q.events(con, n["delay_events"], cfg.start, cfg.export_date, cfg.anchor, busy)
    q.end_state(con, cfg.start, cfg.export_date, bucket)
    q.risk(con, cfg.start, cfg.export_date, cfg.honest_from, n["risk_per_week"])
    q.stock(con, cfg.start, cfg.export_date, n["stock_items"], STOCK_HORIZON)
    return bucket


def write_scaled_contract(cfg: ScaleConfig, out_dir: Path) -> dict[str, int]:
    """Build the scaled package and write it to `out_dir/contract` (staged, then swapped in).
    Refuses a folder that holds a non-synthetic package."""
    _guard(out_dir)
    root = out_dir / cs.CONTRACT_DIR
    staging = out_dir / f".{cs.CONTRACT_DIR}.tmp"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    counts: dict[str, int] = {}
    with duckdb.connect() as con:
        bucket = build(con, cfg)
        for spec in cs.TABLES:
            if spec.optional and spec.name not in TABLE_SQL:
                continue
            sql = TABLE_SQL[spec.name].replace("{export}", cfg.export_date.isoformat())
            table = con.sql(sql).to_arrow_table().select(spec.schema.names).cast(spec.schema)
            pq.write_table(table, staging / spec.file)
            counts[spec.name] = table.num_rows
    manifest = {
        "contract_version": cs.CONTRACT_VERSION,
        "synthetic": True,
        "seed": cfg.seed,
        "scale_factor": cfg.factor,
        "po_bucket_days": bucket,
        "export_date": cfg.export_date.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "row_counts": counts,
    }
    (staging / cs.MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(root, ignore_errors=True)
    staging.rename(root)
    return counts
