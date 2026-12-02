# Step 1 · Email in: builds the ERP contract tables from the raw NTS / Cyberplan tables.
# Input -> output: raw ERP tables (as text, streamed into DuckDB) -> contract tables (Arrow).
# Called by: innova_agent/connections/export_job.py (map entries `build: raw`).
"""The silver Mac's build, run on the raw ERP tables pulled by the export job.

The packages the app was built and back-tested on came from the NTS / Cyberplan export through
the data machine's scripts (`pipeline/build.py`, the prod_to_customer step of `impact_chain.py`,
`export_contract_v3.py`, `build_stock_projection.py`). This module is those scripts, kept as close
to verbatim as the port allows, so the server's package is the same as the data machine's:

- every raw column is loaded as text, exactly as the data machine's `*_clean.parquet` files hold it
  (dates `YYYY-MM-DD HH:MM:SS.mmm`, decimals at their own scale), and the SQL parses it the same way
  (`d()`, `num()`, the trims);
- the export date (`EXPORT_DATE` of export_contract_v3) is the run's `as_of`;
- two values the scripts had hard-coded are settings, never code: the internal production account
  (`ERP_PRODUCTION_ACCOUNT`; empty = the account of most production order lines, as on the data
  machine) and the company (`ERP_COMPANY`; empty = the tables must hold one company only);
- the stock is the data machine's reconstruction (anchor balance rolled forward through the
  movements, dated by the day it was known) up to `as_of`. The anchor is the day the stock view's
  balance refers to (`ERP_STOCK_ANCHOR`; empty = tried in order, see `anchors`), and it is used
  only when the data machine's reconciliation check passes on it; otherwise the stock is left out
  (stock unknown) and the outcome says why. Innova's view is a fixed-date snapshot
  (`giacenze_20251231`): with the movements it still projects to today; a current-stock view is
  asked from Innova IT for live use.

Errors name a table, a column or a check, never a value.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import duckdb
import pyarrow as pa

from steps.shared.contract import schema as cs

LATE_DAYS = 7  # build.py: a line is late when days_late > 7
QTY = "DECIMAL(28,9)"  # build_stock_projection.py: exact sums, DOUBLE only at the end
TOL = 1e-6
STOCK_LABEL = "reconstructed stock, our estimate: ERP stock as last edited, dated by creation day"

# The raw tables and the columns the build reads (the export selects only these).
RAW_COLUMNS: dict[str, tuple[str, ...]] = {
    "testord": ("codditt", "td_tipork", "td_anno", "td_serie", "td_numord", "td_conto", "td_datord"),
    "movord": (
        "codditt", "mo_tipork", "mo_anno", "mo_serie", "mo_numord", "mo_riga", "mo_codart",
        "mo_magaz", "mo_unmis", "mo_quant", "mo_quaeva", "mo_flevas", "mo_prezzo", "mo_datconsor",
        "mo_datcons", "mo_qqdatconsrich", "mo_qqdatconsconf", "mo_datini", "mo_datfin",
        "mo_hhicoptipork", "mo_hhicopanno", "mo_hhicopnumdoc", "mo_hhicopriga",
    ),
    "testmag": (
        "codditt", "tm_tipork", "tm_anno", "tm_serie", "tm_numdoc", "tm_datdoc", "tm_datcreaz",
    ),
    "movmag": (
        "codditt", "mm_tipork", "mm_anno", "mm_serie", "mm_numdoc", "mm_ortipo", "mm_oranno",
        "mm_orserie", "mm_ornum", "mm_orriga", "mm_codart", "mm_unmis", "mm_magaz", "mm_magaz2",
        "mm_causale", "mm_causale2", "mm_quant", "mm_ultagg",
    ),
    "artico": (
        "codditt", "ar_codart", "ar_coddb", "ar_tipo", "ar_makebuy", "ar_forn", "ar_forn2",
        "ar_codappr", "ar_unmis", "ar_famprod", "ar_datins",
    ),
    "distbas": ("codditt", "db_coddb", "db_fantasma", "db_verscorr"),
    "movdis": (
        "codditt", "md_coddb", "md_riga", "md_codfigli", "md_quant", "md_unmis", "md_sfrido",
        "md_dtinval", "md_dtfival", "md_ritardo",
    ),
    "tabcaum": ("tb_codcaum", "tb_esist"),
    "giacenze": ("codditt", "ad_codart", "ad_magaz", "ad_esist"),
    "mrp_new": ("ID", "ERPDOC", "CORDER", "ITEM_CODE", "M_B", "QTY", "STDATE", "DUEDATE", "EXPDATE"),
    "mrp_mod": ("ID", "CODE", "CORDER", "ITEM_CODE", "QTY", "STDATE", "DUEDATE", "EXPDATE"),
}  # fmt: skip

ORDERS = ("testord", "movord", "testmag", "movmag")
TRANSACTIONS = (*ORDERS, "giacenze")
STOCK_RAW = ("giacenze", "movmag", "testmag", "tabcaum", "artico", "testord", "movord")

# Contract table -> the raw tables it is built from.
NEEDS: dict[str, tuple[str, ...]] = {
    cs.PO_LINES.name: ORDERS,
    cs.CUSTOMER_LINES.name: ORDERS,
    cs.PRODUCTION_ORDERS.name: ORDERS,
    cs.PRODUCTION_COMPONENTS.name: ("movord", "testmag", "movmag"),
    cs.SUPPLIER_ITEM_LEADTIMES.name: ORDERS,
    cs.PROD_TO_CUSTOMER.name: ("movord",),
    cs.MRP_PEGGING.name: ("mrp_new",),
    cs.MRP_MOVES.name: ("mrp_mod",),
    cs.ITEM_MASTER.name: ("artico",),
    cs.BOM_HEADER.name: ("distbas",),
    cs.BOM_LINE.name: ("movdis",),
    cs.STOCK_PROJECTION.name: STOCK_RAW,
}

_DUCK = {cs.STR: "VARCHAR", cs.F64: "DOUBLE", cs.I64: "BIGINT", cs.I32: "INTEGER",
         cs.DATE: "DATE", cs.BOOL: "BOOLEAN"}  # fmt: skip

Rows = Sequence[Sequence[Any]]


class RawBuildError(ValueError):
    """The raw tables do not allow the build (names a table, column or check, never a value)."""


@dataclass(frozen=True)
class RawOptions:
    production_account: str = ""  # empty: the account of most production order lines
    company: str = ""  # empty: the tables must hold one company (codditt) only
    stock_anchor: date | None = None  # empty: tried in order, see anchors()
    stock_source_date: date | None = None  # the date the stock view's name carries, if any


@dataclass
class RawResult:
    tables: dict[str, pa.Table]
    warnings: list[str] = field(default_factory=list)
    notes: dict[str, Any] = field(default_factory=dict)


def raw_query(source: str, name: str) -> str:
    """`SELECT <the columns the build reads> FROM <source>` for a plain table or view name."""
    from steps.s01_email_in.sqlguard import IDENTIFIER, UnsafeSqlError

    if not IDENTIFIER.match(source):
        raise UnsafeSqlError("a raw table must be a plain name such as schema.table")
    return f"SELECT {', '.join(RAW_COLUMNS[name])} FROM {source}"


# ---------------------------------------------------------------- loading the raw tables as text


def _text(column: str, kind: pa.DataType) -> str:
    """The value as the data machine's `_clean` files hold it (text, SQL Server's own format)."""
    q = f'"{column}"'
    if pa.types.is_timestamp(kind):
        return f"strftime({q}, '%Y-%m-%d %H:%M:%S.%g')"
    if pa.types.is_date(kind):
        return f"strftime({q}, '%Y-%m-%d') || ' 00:00:00.000'"
    if pa.types.is_decimal(kind):  # the batch's own precision can drop the leading zero
        return f"CAST(CAST({q} AS DECIMAL(38, {kind.scale})) AS VARCHAR)"
    return f"CAST({q} AS VARCHAR)"


def _batch(columns: list[str], rows: Rows) -> pa.Table:
    arrays = []
    for i in range(len(columns)):
        values = [row[i] for row in rows]
        try:
            arrays.append(pa.array(values))
        except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError, OverflowError):
            arrays.append(pa.array([None if v is None else str(v) for v in values], pa.string()))
    return pa.Table.from_arrays(arrays, names=[f"c{i}" for i in range(len(columns))])


def load_raw(
    con: duckdb.DuckDBPyConnection, name: str, chunks: Iterable[tuple[list[str], Rows]]
) -> int:
    """Create `src_<name>` (every column VARCHAR) from the fetched chunks; returns the row count.

    The query may return more columns (a hand-written SELECT): only RAW_COLUMNS are kept, matched
    case-insensitively; a missing one stops the build."""
    wanted = RAW_COLUMNS[name]
    con.execute(
        f"CREATE OR REPLACE TABLE src_{name} (" + ", ".join(f'"{c}" VARCHAR' for c in wanted) + ")"
    )
    total = 0
    for columns, rows in chunks:
        index = {c.lower(): i for i, c in enumerate(columns)}
        missing = [c for c in wanted if c.lower() not in index]
        if missing:
            raise RawBuildError(f"{name}: the source lacks columns {missing}")
        if not rows:
            continue
        picked = [index[c.lower()] for c in wanted]
        batch = _batch([columns[i] for i in picked], [[row[i] for i in picked] for row in rows])
        con.register("raw_batch", batch)
        select = ", ".join(_text(f"c{i}", batch.schema.field(i).type) for i in range(len(wanted)))
        con.execute(f"INSERT INTO src_{name} SELECT {select} FROM raw_batch")
        con.unregister("raw_batch")
        total += len(rows)
    return total


def _one_company(con: duckdb.DuckDBPyConnection, names: Iterable[str], company: str) -> None:
    """Keep one company (codditt). With ERP_COMPANY set, every table keeps only its rows. Without
    it, the transaction tables (orders, movements, stock) must hold one company only, and the
    master tables (items, BOM) are kept whole, as the data machine kept them (its item master
    holds every company's items)."""
    for name in names:
        if "codditt" not in RAW_COLUMNS[name]:
            continue
        if company:
            con.execute(f"DELETE FROM src_{name} WHERE trim(codditt) IS DISTINCT FROM ?", [company])
            continue
        if name not in TRANSACTIONS:
            continue
        (n,) = con.execute(f"SELECT count(DISTINCT trim(codditt)) FROM src_{name}").fetchall()[0]
        if n > 1:
            raise RawBuildError(f"{name}: {n} companies (codditt); set ERP_COMPANY")


# ---------------------------------------------------------------- pipeline/build.py (verbatim SQL)


def _macros(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
CREATE OR REPLACE MACRO d(x) AS CASE WHEN TRY_CAST(x AS TIMESTAMP) BETWEEN TIMESTAMP '1990-01-01' AND TIMESTAMP '2099-12-31' THEN TRY_CAST(x AS TIMESTAMP)::DATE END;
CREATE OR REPLACE MACRO num(x) AS TRY_CAST(x AS DOUBLE);
""")


def production_account(con: duckdb.DuckDBPyConnection, configured: str) -> str:
    """The internal production account: the setting, else the header account of most production
    order lines (build.py's assumption: the other accounts are subcontractors)."""
    if configured.strip():
        return configured.strip()
    row = con.execute("""
        SELECT t.td_conto FROM src_movord m JOIN src_testord t
          ON t.td_tipork=m.mo_tipork AND t.td_anno=m.mo_anno AND t.td_serie=m.mo_serie AND t.td_numord=m.mo_numord
        WHERE m.mo_tipork='H' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1""").fetchall()
    if not row or row[0][0] is None:
        raise RawBuildError("no production order lines: the internal production account is unknown")
    return str(row[0][0])


def build_orders(con: duckdb.DuckDBPyConnection, account: str) -> None:
    """build.py sections 2-5 (tables order_lines .. supplier_item_leadtimes), SQL unchanged except
    the production account (a parameter) and `_repair_status` (a column of the CSV repair only)."""
    con.execute("""
CREATE OR REPLACE TABLE moves_by_orderline AS
SELECT mm.mm_ortipo order_type, mm.mm_oranno a, trim(mm.mm_orserie) s, mm.mm_ornum n, mm.mm_orriga r, mm.mm_tipork doc_type,
       count(*) n_moves, count(DISTINCT tm.tm_numdoc) n_docs,
       min(d(tm.tm_datdoc)) first_date, max(d(tm.tm_datdoc)) last_date, sum(num(mm.mm_quant)) qty_moved
FROM src_movmag mm JOIN src_testmag tm
  ON tm.tm_tipork=mm.mm_tipork AND tm.tm_anno=mm.mm_anno AND tm.tm_serie=mm.mm_serie AND tm.tm_numdoc=mm.mm_numdoc
WHERE mm.mm_ortipo IN ('O','R','H','Y') AND mm.mm_ortipo IS NOT NULL
GROUP BY ALL""")
    con.execute("""
CREATE OR REPLACE TABLE done_by_orderline AS
SELECT order_type, a, s, n, r, sum(n_moves) n_moves, sum(n_docs) n_docs, min(first_date) first_date, max(last_date) last_date, sum(qty_moved) qty_moved
FROM moves_by_orderline
WHERE (order_type='O' AND doc_type IN ('M','L')) OR (order_type='R' AND doc_type IN ('B','A'))
   OR (order_type='H' AND doc_type='T') OR (order_type='Y' AND doc_type='U')
GROUP BY ALL""")
    con.execute("""
CREATE OR REPLACE TABLE order_lines AS
SELECT m.mo_tipork order_type, m.mo_anno a, trim(m.mo_serie) s, m.mo_numord n, m.mo_riga r,
       m.mo_tipork || m.mo_anno || lpad(m.mo_numord, 8, '0') || ' /' || m.mo_riga AS order_code,
       t.td_conto account, left(t.td_conto, 4) account_group, m.mo_codart item, m.mo_magaz warehouse,
       num(m.mo_quant) qty, num(m.mo_quaeva) qty_done_erp, m.mo_flevas closed_flag, num(m.mo_prezzo) price,
       d(t.td_datord) d_order, d(m.mo_datconsor) d_original, d(m.mo_datcons) d_due,
       d(m.mo_qqdatconsrich) d_requested, d(m.mo_qqdatconsconf) d_confirmed,
       d(m.mo_datini) d_plan_start, d(m.mo_datfin) d_plan_end
FROM src_movord m JOIN src_testord t
  ON t.td_tipork=m.mo_tipork AND t.td_anno=m.mo_anno AND t.td_serie=m.mo_serie AND t.td_numord=m.mo_numord
WHERE m.mo_tipork IN ('O','R','H')""")
    con.execute(f"""
CREATE OR REPLACE TABLE po_lines AS
SELECT o.order_code, o.a, o.s, o.n, o.r, o.account supplier, o.account_group supplier_group, o.item, o.warehouse,
       o.qty, o.price, o.qty*o.price line_value, o.closed_flag, o.d_order, o.d_original, o.d_due,
       x.first_date d_first_receipt, x.last_date d_received, x.n_docs n_receipts, x.qty_moved qty_received,
       date_diff('day', o.d_order, o.d_original) lt_planned_days,
       date_diff('day', o.d_order, x.last_date)  lt_actual_days,
       date_diff('day', o.d_original, x.last_date) days_late_vs_original,
       date_diff('day', o.d_due, x.last_date)      days_late_vs_due,
       x.last_date IS NOT NULL received,
       date_diff('day', o.d_original, x.last_date) > {LATE_DAYS} late_vs_original,
       date_diff('day', o.d_due, x.last_date) > {LATE_DAYS} late_vs_due,
       o.d_due <> o.d_original date_changed, o.d_due > o.d_original date_pushed_out,
       date_diff('day', o.d_original, o.d_due) days_moved,
       coalesce(x.n_docs, 0) > 1 partial_delivery,
       x.qty_moved < o.qty * 0.98 short_quantity
FROM order_lines o LEFT JOIN done_by_orderline x
  ON x.order_type='O' AND x.a=o.a AND x.s=o.s AND x.n=o.n AND x.r=o.r
WHERE o.order_type='O'""")
    con.execute(f"""
CREATE OR REPLACE TABLE customer_lines AS
SELECT o.order_code, o.a, o.s, o.n, o.r, o.account customer, o.item, o.warehouse, o.qty, o.price, o.qty*o.price line_value, o.closed_flag,
       o.d_order, o.d_requested, o.d_confirmed, o.d_original, o.d_due,
       x.first_date d_first_shipment, x.last_date d_shipped, x.n_docs n_shipments, x.qty_moved qty_shipped,
       date_diff('day', o.d_requested, x.last_date) days_late_vs_requested,
       date_diff('day', o.d_confirmed, x.last_date) days_late_vs_confirmed,
       date_diff('day', o.d_original,  x.last_date) days_late_vs_original,
       date_diff('day', o.d_due,       x.last_date) days_late_vs_due,
       date_diff('day', o.d_requested, o.d_confirmed) confirmed_minus_requested,
       x.last_date IS NOT NULL shipped,
       date_diff('day', o.d_requested, x.last_date) > {LATE_DAYS} late_vs_requested,
       date_diff('day', o.d_confirmed, x.last_date) > {LATE_DAYS} late_vs_confirmed,
       o.d_due <> o.d_original date_changed, o.d_due > o.d_original date_pushed_out,
       coalesce(x.n_docs, 0) > 1 partial_delivery
FROM order_lines o LEFT JOIN done_by_orderline x
  ON x.order_type='R' AND x.a=o.a AND x.s=o.s AND x.n=o.n AND x.r=o.r
WHERE o.order_type='R'""")
    con.execute(
        f"""
CREATE OR REPLACE TABLE production_orders AS
SELECT o.order_code, o.a, o.s, o.n, o.r, o.account, o.account <> $account subcontracted, o.item, o.warehouse, o.qty, o.closed_flag,
       o.d_order, o.d_plan_start, o.d_plan_end, o.d_original, o.d_due,
       x.first_date d_first_receipt, x.last_date d_completed, x.qty_moved qty_produced,
       date_diff('day', o.d_original, x.last_date) days_late_vs_original,
       date_diff('day', o.d_due, x.last_date) days_late_vs_due,
       date_diff('day', o.d_original, x.last_date) > {LATE_DAYS} late_vs_original,
       o.d_due <> o.d_original date_changed
FROM order_lines o LEFT JOIN done_by_orderline x
  ON x.order_type='H' AND x.a=o.a AND x.s=o.s AND x.n=o.n AND x.r=o.r
WHERE o.order_type='H'""",
        {"account": account},
    )
    con.execute("""
CREATE OR REPLACE TABLE production_components AS
SELECT m.mo_anno a, trim(m.mo_serie) s, m.mo_numord n, m.mo_riga r,
       'H' || m.mo_anno || lpad(m.mo_numord, 8, '0') AS production_order, m.mo_codart component,
       num(m.mo_quant) qty_required, d(m.mo_datcons) d_needed,
       x.first_date d_first_issue, x.last_date d_issued, x.qty_moved qty_issued,
       date_diff('day', d(m.mo_datcons), x.last_date) days_issue_vs_needed
FROM src_movord m LEFT JOIN done_by_orderline x
  ON x.order_type='Y' AND x.a=m.mo_anno AND x.s=trim(m.mo_serie) AND x.n=m.mo_numord AND x.r=m.mo_riga
WHERE m.mo_tipork='Y'""")
    con.execute("""
CREATE OR REPLACE TABLE supplier_item_leadtimes AS
SELECT supplier, item, count(*) received_lines,
       median(lt_planned_days) median_lt_planned, median(lt_actual_days) median_lt_actual,
       quantile_cont(lt_actual_days, 0.8) p80_lt_actual,
       median(lt_actual_days) - median(lt_planned_days) lt_gap_days,
       round(avg(late_vs_original::INT)*100, 1) pct_late
FROM po_lines WHERE received AND lt_planned_days >= 0 GROUP BY supplier, item HAVING count(*) >= 3""")
    # impact_chain.py, step 1: the as-built link production order line -> customer order line
    con.execute("""
CREATE OR REPLACE TABLE prod_to_customer AS
SELECT trim(mo_anno) a, trim(mo_serie) s, trim(mo_numord) n, trim(mo_riga) r,
       trim(mo_hhicoptipork) ic_type, trim(mo_hhicopanno) ic_a, trim(mo_hhicopnumdoc) ic_n, trim(mo_hhicopriga) ic_r
FROM src_movord WHERE mo_tipork='H' AND trim(mo_hhicoptipork)='R' AND trim(mo_hhicopnumdoc) NOT IN ('', '0', 'NULL')""")


# ---------------------------------------------------------------- export_contract_v3.py selections


def contract_sql(name: str, as_of: date) -> str:
    """The SELECT that gives one ERP-sourced contract table (export_contract_v3.TABLES), with the
    export date = as_of for the Cyberplan history."""
    spec = cs.BY_NAME[name]
    cut = as_of.isoformat()
    sources = {
        cs.MRP_PEGGING.name: ("src_mrp_new", f"left(EXPDATE, 10) <= '{cut}'"),
        cs.MRP_MOVES.name: ("src_mrp_mod", f"left(EXPDATE, 10) <= '{cut}'"),
        cs.ITEM_MASTER.name: ("src_artico", None),
        cs.BOM_HEADER.name: ("src_distbas", None),
        cs.BOM_LINE.name: ("src_movdis", None),
    }
    source, where = sources.get(name, (name, None))
    parts = [f'CAST("{column}" AS {_DUCK[kind]}) AS "{column}"' for column, kind in spec.columns]
    sql = f"SELECT {', '.join(parts)} FROM {source}"
    return sql + (f" WHERE {where}" if where else "")


def to_contract(con: duckdb.DuckDBPyConnection, name: str, sql: str) -> pa.Table:
    return con.sql(sql).to_arrow_table().cast(cs.BY_NAME[name].schema)


# ---------------------------------------------------------------- build_stock_projection.py


def _day(text: str) -> str:
    return f"CAST(CAST({text} AS TIMESTAMP) AS DATE)"


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[Any, ...]:
    rows = con.execute(sql).fetchall()
    return rows[0] if rows else ()


def stock_inputs(con: duckdb.DuckDBPyConnection) -> None:
    """load_headers, load_signs, load_moves, load_snapshot and the scope/unit derivations of the data
    machine (R1, R3, R5): the same SQL on the src_ tables; a failed check raises RawBuildError."""
    con.execute(f"""
        CREATE OR REPLACE TABLE hdr AS
        SELECT codditt, tm_tipork, tm_anno, tm_serie, tm_numdoc,
               {_day("tm_datdoc")} AS d, {_day("tm_datcreaz")} AS c
        FROM src_testmag""")
    n, keys, no_date = _one(con, """
        SELECT count(*), count(DISTINCT (codditt, tm_tipork, tm_anno, tm_serie, tm_numdoc)),
               count(*) FILTER (d IS NULL) FROM hdr""")  # fmt: skip
    if n != keys:
        raise RawBuildError("testmag: header key not unique")
    if no_date:
        raise RawBuildError("testmag: headers without a document date")
    con.execute("""
        CREATE OR REPLACE TABLE sign AS
        SELECT tb_codcaum AS code, CAST(tb_esist AS INTEGER) AS sgn FROM src_tabcaum""")
    n, codes, bad = _one(con, """SELECT count(*), count(DISTINCT code),
        count(*) FILTER (sgn NOT IN (-1, 0, 1)) FROM sign""")  # fmt: skip
    if n != codes or bad:
        raise RawBuildError("tabcaum: movement-reason code not unique or a sign outside -1/0/+1")
    con.execute(f"""
        CREATE OR REPLACE TABLE line AS
        SELECT upper(trim(m.mm_codart)) AS item, trim(m.mm_magaz) AS wh1, trim(coalesce(m.mm_magaz2, '')) AS wh2,
               s1.sgn AS sgn1, s2.sgn AS sgn2, s1.code IS NULL AS reason1_unknown,
               CAST(m.mm_quant AS {QTY}) AS q,
               h.d, coalesce(h.c, h.d) AS c, {_day("m.mm_ultagg")} AS edited, h.d IS NULL AS no_header
        FROM src_movmag m
        LEFT JOIN hdr h ON h.codditt = m.codditt AND h.tm_tipork = m.mm_tipork AND h.tm_anno = m.mm_anno
                       AND h.tm_serie = m.mm_serie AND h.tm_numdoc = m.mm_numdoc
        LEFT JOIN sign s1 ON s1.code = m.mm_causale
        LEFT JOIN sign s2 ON s2.code = m.mm_causale2""")
    no_header, no_reason, no_qty, no_item = _one(con, """
        SELECT count(*) FILTER (no_header), count(*) FILTER (reason1_unknown),
               count(*) FILTER (q IS NULL), count(*) FILTER (item IS NULL OR item = '') FROM line""")  # fmt: skip
    if no_header or no_reason or no_qty or no_item:
        raise RawBuildError(
            "movmag: lines without a header, a known movement reason, a quantity or an item"
        )
    (unsigned,) = _one(con, "SELECT count(DISTINCT wh2) FROM line WHERE wh2 <> '' AND sgn2 IS NULL")
    if unsigned > 1:
        raise RawBuildError("movmag: second-leg warehouses whose reason is missing in tabcaum")
    con.execute("""
        CREATE OR REPLACE TABLE mv AS
        SELECT item, warehouse, d, c, sum(qty) AS qty, count(*) AS n_legs,
               count(*) FILTER (edited > d) AS n_edited
        FROM (SELECT item, wh1 AS warehouse, sgn1 * q AS qty, d, c, edited FROM line WHERE sgn1 <> 0
              UNION ALL
              SELECT item, wh2, sgn2 * q, d, c, edited FROM line WHERE wh2 <> '' AND sgn2 <> 0)
        GROUP BY item, warehouse, d, c""")
    con.execute("DROP TABLE line")
    (no_qty,) = _one(
        con, f"SELECT count(*) FILTER (TRY_CAST(ad_esist AS {QTY}) IS NULL) FROM src_giacenze"
    )
    if no_qty:
        raise RawBuildError("giacenze: rows without a readable ad_esist")
    con.execute(f"""
        CREATE OR REPLACE TABLE snap AS
        SELECT upper(trim(ad_codart)) AS item, trim(ad_magaz) AS warehouse,
               sum(CAST(ad_esist AS {QTY})) AS a, count(*) AS n_rows
        FROM src_giacenze GROUP BY 1, 2""")
    # derive_warehouses (R1): the main one + the subcontractor set, from the data
    con.execute("""
        CREATE OR REPLACE TABLE prod AS
        SELECT upper(trim(a)) AS a, upper(trim(s)) AS s, upper(trim(n)) AS n,
               bool_or(subcontracted) AS sub, count(DISTINCT subcontracted) AS k
        FROM production_orders GROUP BY 1, 2, 3""")
    if _one(con, "SELECT count(*) FROM prod WHERE k > 1")[0]:
        raise RawBuildError("production orders with a mixed subcontracted flag")
    con.execute("""
        CREATE OR REPLACE TABLE demand_wh AS
        SELECT trim(y.mo_magaz) AS warehouse, count(*) AS n, count(*) FILTER (p.sub) AS n_sub
        FROM src_movord y
        LEFT JOIN prod p ON p.a = upper(trim(y.mo_anno)) AND p.s = upper(trim(y.mo_serie))
                        AND p.n = upper(trim(y.mo_numord))
        WHERE y.mo_tipork = 'Y' GROUP BY 1""")
    (ties,) = _one(
        con, "SELECT count(*) FILTER (n = (SELECT max(n) FROM demand_wh)) FROM demand_wh"
    )
    if ties != 1:
        raise RawBuildError("main warehouse is not unique")
    con.execute("""
        CREATE OR REPLACE TABLE scope AS
        SELECT warehouse, n = (SELECT max(n) FROM demand_wh) AS is_main
        FROM demand_wh WHERE n = (SELECT max(n) FROM demand_wh) OR n_sub = n""")
    # derive_unit_mismatch (R3): items with a line in another unit are left out (stock unknown)
    con.execute("""
        CREATE OR REPLACE TABLE item_unit AS
        SELECT upper(trim(ar_codart)) AS item, upper(trim(coalesce(ar_unmis, ''))) AS unit,
               ar_datins FROM src_artico""")
    n, items = _one(con, "SELECT count(*), count(DISTINCT item) FROM item_unit")
    if n != items:
        raise RawBuildError("artico: item code not unique after upper(trim())")
    con.execute("""
        CREATE OR REPLACE TABLE mismatch AS
        SELECT x.item
        FROM (SELECT DISTINCT upper(trim(mm_codart)) AS item, upper(trim(coalesce(mm_unmis, ''))) AS unit
              FROM src_movmag
              UNION ALL
              SELECT DISTINCT upper(trim(mo_codart)), upper(trim(coalesce(mo_unmis, '')))
              FROM src_movord WHERE mo_tipork = 'O') x
        LEFT JOIN item_unit u USING (item)
        WHERE u.item IS NULL OR u.unit <> x.unit
        GROUP BY x.item""")


def reconciles(con: duckdb.DuckDBPyConnection, anchor: date) -> tuple[int, int]:
    """check_reconciliation (i): items created in the anchor's year start from zero, so their
    stock-table balance equals their movements dated up to the anchor, in every warehouse.
    Returns (pairs with a stock-table row compared, of them equal)."""
    a = anchor.isoformat()
    row = _one(
        con,
        f"""
        WITH born AS (SELECT item FROM item_unit WHERE year(TRY_CAST(ar_datins AS TIMESTAMP)) = {anchor.year}),
        at_anchor AS (SELECT item, warehouse, sum(qty) AS q FROM mv WHERE d <= DATE '{a}' GROUP BY 1, 2),
        p AS (SELECT item, warehouse FROM snap UNION SELECT item, warehouse FROM mv),
        r AS (SELECT s.item IS NOT NULL AS has_row,
                     abs(CAST(coalesce(s.a, 0) - coalesce(m.q, 0) AS DOUBLE)) <= {TOL} AS equal
              FROM p JOIN born USING (item) LEFT JOIN snap s USING (item, warehouse)
              LEFT JOIN at_anchor m USING (item, warehouse))
        SELECT count(*), count(*) FILTER (equal), count(*) FILTER (has_row),
               count(*) FILTER (has_row AND equal) FROM r""",
    )
    pairs, equal, with_row, with_row_equal = row
    if pairs != equal:
        return with_row, -1
    return with_row, with_row_equal


def stock_table(con: duckdb.DuckDBPyConnection, anchor: date, through: date) -> pa.Table:
    """build_table: the anchor balance rolled forward, one row per (item, warehouse) and day the
    balance changed, each dated by the day it was known (greatest(document day, creation day))."""
    a, t = anchor.isoformat(), through.isoformat()
    con.execute("""
        CREATE OR REPLACE TABLE pairs AS
        SELECT item, warehouse, s.is_main
        FROM (SELECT item, warehouse FROM snap UNION SELECT item, warehouse FROM mv) p
        JOIN scope s USING (warehouse)
        WHERE item NOT IN (SELECT item FROM mismatch)""")
    con.execute(f"""
        CREATE OR REPLACE TABLE late AS
        SELECT m.item, m.warehouse, m.d, m.c, greatest(m.d, m.c) AS eff, m.qty
        FROM mv m JOIN pairs USING (item, warehouse)
        WHERE m.d > DATE '{a}' OR m.c > DATE '{a}'""")
    con.execute(f"""
        CREATE OR REPLACE TABLE stock AS
        WITH opening AS (
            SELECT p.item, p.warehouse, DATE '{a}' AS day,
                   coalesce(s.a, 0) - coalesce(sum(l.qty) FILTER (l.d <= DATE '{a}'), 0) AS qty
            FROM pairs p LEFT JOIN snap s USING (item, warehouse) LEFT JOIN late l USING (item, warehouse)
            GROUP BY p.item, p.warehouse, s.a),
        change AS (
            SELECT item, warehouse, eff AS day, sum(qty) AS qty
            FROM late WHERE eff <= DATE '{t}' GROUP BY item, warehouse, eff)
        SELECT day AS snapshot_on, item, warehouse, day,
               CAST(sum(qty) OVER (PARTITION BY item, warehouse ORDER BY day) AS DOUBLE) AS on_hand,
               CAST(NULL AS DOUBLE) AS safety_stock, 'reconstructed' AS source
        FROM (SELECT * FROM opening UNION ALL SELECT * FROM change)""")
    return to_contract(con, cs.STOCK_PROJECTION.name, "SELECT * FROM stock")


def source_date(source: str) -> date | None:
    """The date a fixed-date stock view names (`..._YYYYMMDD`), else None."""
    match = re.search(r"(\d{8})$", source.strip())
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%d").date()
    except ValueError:
        return None


def anchors(as_of: date, configured: date | None, named: date | None = None) -> tuple[date, ...]:
    """The anchor days tried, in order: the setting alone; else the date the stock view names and
    the year end before it (the data machine's `giacenze_20251231` held the balance at the end of
    2024 by document date), the year end before as_of, and as_of (a current-stock view)."""
    if configured is not None:
        return (configured,)
    tried: list[date] = []
    if named is not None:
        tried += [named, date(named.year - 1, 12, 31)]
    tried += [date(as_of.year - 1, 12, 31), as_of]
    return tuple(dict.fromkeys(d for d in tried if d <= as_of))


# ---------------------------------------------------------------- the whole build


def build(
    con: duckdb.DuckDBPyConnection,
    wanted: Iterable[str],
    as_of: date,
    options: RawOptions,
    loaded: set[str],
) -> RawResult:
    """Build the wanted contract tables from the loaded src_ tables (load_raw first)."""
    wanted = list(wanted)
    missing = sorted({r for t in wanted for r in NEEDS[t]} - loaded)
    if missing:
        raise RawBuildError(f"raw tables not loaded: {missing}")
    _one_company(con, sorted(loaded), options.company)
    _macros(con)
    result = RawResult(tables={})
    if any(set(NEEDS[t]) & set(ORDERS) for t in wanted):
        account = production_account(con, options.production_account)
        result.notes["production_account"] = "setting" if options.production_account else "derived"
        build_orders(con, account)
    for name in wanted:
        if name != cs.STOCK_PROJECTION.name:
            result.tables[name] = to_contract(con, name, contract_sql(name, as_of))
    if cs.STOCK_PROJECTION.name in wanted:
        _stock(con, as_of, options, result)
    return result


def _stock(
    con: duckdb.DuckDBPyConnection, as_of: date, options: RawOptions, out: RawResult
) -> None:
    try:
        stock_inputs(con)
    except RawBuildError as exc:
        out.warnings.append(f"stock_projection left out: {exc}")
        return
    for anchor in anchors(as_of, options.stock_anchor, options.stock_source_date):
        compared, equal = reconciles(con, anchor)
        if compared and equal == compared:
            out.tables[cs.STOCK_PROJECTION.name] = stock_table(con, anchor, as_of)
            out.notes["stock"] = {
                "label": STOCK_LABEL,
                "anchor": anchor.isoformat(),
                "through": as_of.isoformat(),
                "reconciliation_pairs": compared,
            }
            return
    out.warnings.append(
        "stock_projection left out: the stock table does not reconcile with the movements at "
        "any anchor tried (set ERP_STOCK_ANCHOR)"
    )
