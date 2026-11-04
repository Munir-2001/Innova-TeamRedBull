"""Read-only access to DATA_DIR (DuckDB + Parquet, layout of `docs/data-dictionary.md` §1).

One in-memory DuckDB connection per data version: the analytics DB is attached READ_ONLY and
the parquet files are read in place. Two helper tables are materialised once:
`lines` (po_lines + key) and `line_emails` (email ↔ PO line links narrowed by `items`, joined
with the rules annotation and the latest LLM note). Every query that feeds the UI filters by
`as_of` here, so nothing dated later can reach the domain rules.
"""

import json
import logging
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from innova_agent.importer.sources import SourceShapeError, canonical_emails_sql
from innova_agent.machine import ensure_store_allowed
from innova_agent.readmodel.domain import EmailFact, LineFacts

log = logging.getLogger(__name__)

ANALYTICS_DB = "innova_analytics.duckdb"
EMAIL_FILES = {
    "emails": "emails/emails.parquet",
    "email_annotations": "emails/email_annotations.parquet",
    "email_order_links": "emails/email_order_links.parquet",
    "email_llm_notes": "emails/email_llm_notes.parquet",
}
# Only the current export; older copies (e.g. predictions_test_v1_ordercode_only) are ignored.
PREDICTIONS_FILE = "model/predictions_test.parquet"
REFERENCE_SUPPLIERS = "reference/suppliers.parquet"
REFERENCE_ITEMS = "reference/items.parquet"
MANIFEST = "MANIFEST.json"
# Impact v1 (as built): a component demand is linked to a PO line when it needs the PO item
# between the order date and the ERP promise + IMPACT_WINDOW_DAYS. Sources are generic so a
# BOM explosion or pegging source can be added beside "as_built" later.
IMPACT_WINDOW_DAYS = 30
IMPACT_SOURCE = "as_built"
IMPACT_CONFIDENCE = "medium"  # item match within a date window, not a pegging record
Row = dict[str, Any]
CONFIDENCE_RANK = "CASE confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END"


def _sql_str(value: object) -> str:
    """A single-quoted SQL string literal (paths cannot be bound as parameters in ATTACH or
    read_parquet), so a DATA_DIR such as /Users/o'neil/data still works."""
    return "'" + str(value).replace("'", "''") + "'"


class DataUnavailableError(RuntimeError):
    """DATA_DIR is missing or incomplete."""


@dataclass(frozen=True)
class DataMeta:
    data_start: date
    data_end: date
    synthetic: bool


# Every file DataStore reads. `signature` stats only these: it runs on every API request, and
# DATA_DIR may hold many unrelated files (mbox exports, older parquet copies, ...).
DATA_FILES = (
    ANALYTICS_DB,
    f"{ANALYTICS_DB}.wal",
    *EMAIL_FILES.values(),
    PREDICTIONS_FILE,
    REFERENCE_SUPPLIERS,
    REFERENCE_ITEMS,
    MANIFEST,
)


def signature(data_dir: Path) -> tuple[tuple[str, float], ...]:
    """Changes whenever a data file is added, replaced or removed, so caches can be dropped.
    A missing file counts as mtime -1; a file vanishing mid-replacement never raises."""
    stamps = []
    for rel in DATA_FILES:
        try:
            mtime = (data_dir / rel).stat().st_mtime
        except OSError:
            mtime = -1.0
        stamps.append((rel, mtime))
    return tuple(stamps)


class DataStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        missing = [
            rel for rel in (ANALYTICS_DB, *EMAIL_FILES.values()) if not (data_dir / rel).exists()
        ]
        if missing:
            raise DataUnavailableError(f"DATA_DIR is missing {', '.join(missing)}")
        ensure_store_allowed(data_dir)  # MACHINE=laptop: synthetic only (innova_agent.machine)
        self._con = duckdb.connect(":memory:")
        self._lock = threading.Lock()
        self._con.execute("SET TimeZone = 'Europe/Rome'")
        self._con.execute(f"ATTACH {_sql_str(data_dir / ANALYTICS_DB)} AS a (READ_ONLY)")
        self._create_views()
        self._materialise()
        self.meta = self._meta()
        self.supplier_names = self._reference(REFERENCE_SUPPLIERS, "supplier", "name")
        self.item_descriptions = self._reference(REFERENCE_ITEMS, "item", "description")

    # -- setup ----------------------------------------------------------------------------
    def _parquet(self, rel: str) -> str:
        return f"read_parquet({_sql_str(self.data_dir / rel)}, union_by_name = true)"

    def _create_views(self) -> None:
        con = self._con
        for name in ("po_lines", "production_components", "prod_customer_chain"):
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM a.{name}")
        # Production-order headers: components and customer links hang off (a, s, n).
        con.execute(
            "CREATE VIEW prod_headers AS SELECT a, s, n, min(d_order) AS d_order "
            "FROM a.production_orders GROUP BY a, s, n"
        )
        for name, rel in EMAIL_FILES.items():
            source = self._parquet(rel)
            if name == "emails":
                columns = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()}
                try:
                    select = canonical_emails_sql(source, columns)
                except SourceShapeError as exc:
                    raise DataUnavailableError(str(exc)) from exc
                con.execute(f"CREATE VIEW emails AS {select}")
            else:
                con.execute(f"CREATE VIEW {name} AS SELECT * FROM {source}")
        if (self.data_dir / PREDICTIONS_FILE).is_file():
            source = self._parquet(PREDICTIONS_FILE)
            columns = {row[0] for row in con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()}
            if not {"a", "s", "n", "r"} <= columns:
                raise DataUnavailableError(
                    "model/predictions_test.parquet has no (a, s, n, r) key: "
                    "re-export it with the full PO-line key (order_code is display-only)"
                )
            # One score per PO line, joined on the full key; order_code is not unique.
            con.execute(
                "CREATE VIEW predictions AS SELECT a::VARCHAR AS a, s::VARCHAR AS s, "
                "n::VARCHAR AS n, r::VARCHAR AS r, p_late_order_time AS score "
                f"FROM {source}"
            )
        else:
            con.execute(
                "CREATE VIEW predictions AS SELECT NULL::VARCHAR AS a, NULL::VARCHAR AS s, "
                "NULL::VARCHAR AS n, NULL::VARCHAR AS r, NULL::DOUBLE AS score WHERE false"
            )

    def _materialise(self) -> None:
        con = self._con
        con.execute(
            "CREATE TABLE lines AS SELECT a || '-' || s || '-' || n || '-' || r AS key, * "
            "FROM po_lines"
        )
        con.execute(
            """
            CREATE TABLE email_facts AS
            WITH notes AS (
                SELECT * FROM email_llm_notes
                QUALIFY row_number() OVER (PARTITION BY email_id ORDER BY processed_at DESC) = 1
            )
            SELECT e.email_id::BIGINT AS email_id, e.thread_id, e.sent_at,
                   CAST(e.sent_at AS DATE) AS sent_on,
                   coalesce(an.direction, 'other') AS direction,
                   CASE WHEN an.direction = 'supplier_to_innova'
                        THEN coalesce(nt.event_type, an.event_type) ELSE an.event_type END AS event,
                   coalesce(nt.reason_category, an.reason_category) AS reason_category,
                   nt.reason_summary AS summary, nt.new_delivery_date, nt.affects_delivery
            FROM emails e
            LEFT JOIN email_annotations an ON an.email_id = e.email_id
            LEFT JOIN notes nt ON nt.email_id = e.email_id
            """
        )
        con.execute(
            f"""
            CREATE TABLE line_emails AS
            SELECT l.key, l.supplier, k.confidence AS link_confidence, f.*
            FROM email_order_links k
            JOIN lines l ON l.a = k.a AND l.s = k.s AND l.n = k.n
                 AND (k.items IS NULL OR list_contains(string_split(k.items, '|'), l.item))
            JOIN email_facts f ON f.email_id = k.email_id
            QUALIFY row_number() OVER (
                PARTITION BY l.key, f.email_id ORDER BY {CONFIDENCE_RANK}) = 1
            """
        )
        con.execute("CREATE INDEX line_emails_key ON line_emails (key)")

    def _meta(self) -> DataMeta:
        row = self._con.execute(
            "SELECT min(d_order), max(greatest(d_order, coalesce(d_received, d_order))) FROM lines"
        ).fetchone()
        if row is None or row[0] is None:
            raise DataUnavailableError("po_lines is empty")
        data_start, data_end = row
        synthetic = False
        manifest = self.data_dir / MANIFEST
        if manifest.exists():
            payload = json.loads(manifest.read_text("utf-8"))
            synthetic = bool(payload.get("synthetic"))
            if payload.get("export_date"):
                data_end = date.fromisoformat(payload["export_date"])
        return DataMeta(data_start=data_start, data_end=data_end, synthetic=synthetic)

    def _reference(self, rel: str, key: str, value: str) -> dict[str, str]:
        if not (self.data_dir / rel).exists():
            return {}
        rows = self._con.execute(f"SELECT {key}, {value} FROM {self._parquet(rel)}").fetchall()
        return {str(k): str(v) for k, v in rows if v is not None}

    # -- queries --------------------------------------------------------------------------
    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._con.execute(sql, params or {}).fetchall()

    def load_facts(
        self,
        as_of: date,
        *,
        open_only: bool = False,
        keys: list[str] | None = None,
        supplier: str | None = None,
        with_downstream: bool = True,
    ) -> list[LineFacts]:
        """Lines ordered by as_of, with their emails (sent by as_of) and as_of-safe extras."""
        where = ["d_order <= $as_of"]
        params: dict[str, Any] = {"as_of": as_of}
        if open_only:
            where.append("(d_received > $as_of OR (d_received IS NULL AND closed_flag = 'C'))")
        if keys is not None:
            where.append("key IN (SELECT unnest($keys::VARCHAR[]))")
            params["keys"] = keys
        if supplier is not None:
            where.append("supplier = $supplier")
            params["supplier"] = supplier
        downstream = (
            f"""SELECT l.key, count(DISTINCT l.prod_order) AS prod,
                       count(DISTINCT c.customer_line) AS cust, min(c.due) AS cust_due
                FROM ({_LINKS_SQL}) l LEFT JOIN ({_CUSTOMER_SQL}) c
                     ON c.key = l.key AND c.prod_order = l.prod_order
                GROUP BY l.key"""
            if with_downstream
            else "SELECT NULL::VARCHAR AS key, 0 AS prod, 0 AS cust, NULL::DATE AS cust_due "
            "WHERE false"
        )
        sql = f"""
            WITH sel AS (SELECT * FROM lines WHERE {" AND ".join(where)}),
            ds AS ({downstream}),
            sh AS (SELECT supplier, count(*) AS n_received,
                          avg(((d_received - d_original) > 7)::INT) AS late_rate
                   FROM lines WHERE d_received <= $as_of GROUP BY supplier)
            SELECT sel.key, sel.a, sel.s, sel.n, sel.r, sel.order_code, sel.supplier,
                   sel.supplier_group, sel.item, sel.qty, sel.price, sel.warehouse,
                   sel.closed_flag, sel.d_order, sel.d_original, sel.d_due, sel.d_first_receipt,
                   sel.d_received, p.score, coalesce(ds.prod, 0), coalesce(ds.cust, 0), ds.cust_due,
                   sh.late_rate, coalesce(sh.n_received, 0)
            FROM sel
            LEFT JOIN predictions p ON p.a = sel.a AND p.s = sel.s AND p.n = sel.n AND p.r = sel.r
            LEFT JOIN ds ON ds.key = sel.key
            LEFT JOIN sh ON sh.supplier = sel.supplier
            ORDER BY sel.d_original, sel.key
        """  # noqa: S608 - only fixed fragments are interpolated; values are parameters
        rows = self.query(sql, params)
        emails = self._emails_for([r[0] for r in rows], as_of)
        return [_facts(row, emails.get(row[0], ())) for row in rows]

    def _emails_for(self, keys: list[str], as_of: date) -> dict[str, tuple[EmailFact, ...]]:
        if not keys:
            return {}
        rows = self.query(
            """SELECT key, email_id, thread_id, sent_at, sent_on, direction, event,
                      reason_category, summary, new_delivery_date, affects_delivery,
                      link_confidence
               FROM line_emails
               WHERE sent_on <= $as_of AND key IN (SELECT unnest($keys::VARCHAR[]))
               ORDER BY key, sent_at, email_id""",
            {"as_of": as_of, "keys": keys},
        )
        grouped: dict[str, list[EmailFact]] = {}
        for row in rows:
            grouped.setdefault(row[0], []).append(EmailFact(*row[1:]))
        return {k: tuple(v) for k, v in grouped.items()}

    def downstream_detail(self, facts: LineFacts, as_of: date) -> tuple[list[Row], list[Row]]:
        """Production orders and customer lines that need this PO line (impact v1)."""
        params = {"as_of": as_of, "keys": [facts.key]}
        sel = "(SELECT * FROM lines WHERE key IN (SELECT unnest($keys::VARCHAR[])))"
        prods = self.query(
            f"""WITH sel AS {sel}
                SELECT l.prod_order, coalesce(any_value(ch.product), ''), min(l.d_needed),
                       min(ch.prod_due)
                FROM ({_LINKS_SQL}) l
                LEFT JOIN prod_customer_chain ch ON ch.a = l.pa AND ch.s = l.ps AND ch.n = l.pn
                GROUP BY l.prod_order ORDER BY min(l.d_needed), l.prod_order""",  # noqa: S608
            params,
        )
        customers = self.query(
            f"""WITH sel AS {sel}
                SELECT customer_line, any_value(customer), min(d_requested), min(d_confirmed)
                FROM ({_CUSTOMER_SQL})
                GROUP BY customer_line ORDER BY min(due) NULLS LAST, customer_line""",  # noqa: S608
            params,
        )
        return (
            [
                {"prod_order": p, "product": prod, "d_needed": need, "prod_due": due}
                for p, prod, need, due in prods
            ],
            [
                {
                    "customer_line": line,
                    "customer": customer or "",
                    "d_requested": requested,
                    "d_confirmed": confirmed,
                }
                for line, customer, requested, confirmed in customers
            ],
        )

    def chasers(self, start: date, as_of: date) -> list[Row]:
        """Innova emails to suppliers in [start, as_of], one row per (supplier, email)."""
        rows = self.query(
            """SELECT DISTINCT le.supplier, le.email_id, le.sent_on FROM line_emails le
               WHERE le.direction = 'innova_to_supplier'
                 AND le.sent_on BETWEEN $start AND $as_of""",
            {"start": start, "as_of": as_of},
        )
        return [{"supplier": sup, "email_id": eid, "sent_on": day} for sup, eid, day in rows]

    def customer_links(self, keys: list[str], as_of: date) -> list[Row]:
        """Customer lines (not shipped at as_of) served by the given PO lines, one row per pair."""
        if not keys:
            return []
        rows = self.query(
            f"""WITH sel AS (SELECT * FROM lines WHERE key IN (SELECT unnest($keys::VARCHAR[])))
                SELECT c.key, c.customer_line, any_value(c.customer), min(c.due),
                       coalesce(any_value(ch.product), '')
                FROM ({_CUSTOMER_SQL}) c
                LEFT JOIN prod_customer_chain ch ON ch.customer_line = c.customer_line
                GROUP BY c.key, c.customer_line""",  # noqa: S608
            {"as_of": as_of, "keys": keys},
        )
        return [
            {"key": k, "customer_line": line, "customer": cust or "", "due": due, "product": prod}
            for k, line, cust, due, prod in rows
        ]

    def email(self, email_id: int, as_of: date) -> Row | None:
        rows = self.query(
            """SELECT e.email_id, e.sent_at, coalesce(an.direction, 'other'), e.subject, e.body,
                       CASE WHEN an.direction = 'supplier_to_innova' THEN an.supplier_tag
                            ELSE 'INNOVA' END
                FROM emails e
                LEFT JOIN email_annotations an ON an.email_id = e.email_id
                WHERE e.email_id = $id AND CAST(e.sent_at AS DATE) <= $as_of""",  # noqa: S608
            {"id": email_id, "as_of": as_of},
        )
        if not rows:
            return None
        email_id_, sent_at, direction, subject, body, tag = rows[0]
        return {
            "email_id": email_id_,
            "sent_at": sent_at,
            "direction": direction,
            "subject": subject or "",
            "body": body or "",
            "sender_tag": tag or "",
        }

    def outbound(self, start: date, as_of: date, exclude: tuple[str, ...]) -> list[Row]:
        """Innova's emails sent in [start, as_of], one row per email with its first line."""
        rows = self.query(
            """SELECT le.email_id, min(le.key) AS key, any_value(le.sent_at),
                       any_value(le.sent_on), any_value(le.event),
                       any_value(e.subject), any_value(e.body)
                FROM line_emails le
                JOIN emails e ON e.email_id = le.email_id
                WHERE le.direction = 'innova_to_supplier' AND le.sent_on BETWEEN $start AND $as_of
                  AND coalesce(le.event, '') NOT IN (SELECT unnest($exclude::VARCHAR[]))
                GROUP BY le.email_id
                ORDER BY any_value(le.sent_at) DESC""",  # noqa: S608
            {"start": start, "as_of": as_of, "exclude": list(exclude)},
        )
        keys = ("email_id", "key", "sent_at", "sent_on", "event", "subject", "body")
        return [dict(zip(keys, row, strict=True)) for row in rows]

    def search_keys(self, q: str, as_of: date, limit: int) -> list[str]:
        pattern = _like_pattern(q)
        names = [k for k, v in self.supplier_names.items() if q.lower() in v.lower()]
        rows = self.query(
            r"""SELECT key FROM lines
               WHERE d_order <= $as_of AND (
                   lower(order_code) LIKE $p ESCAPE '\' OR lower(item) LIKE $p ESCAPE '\'
                   OR supplier LIKE $p ESCAPE '\'
                   OR (substr(a, 3) || '/' || lpad(n, 5, '0') || '·' || r) LIKE $p ESCAPE '\'
                   OR supplier IN (SELECT unnest($names::VARCHAR[])))
               ORDER BY d_order DESC LIMIT $limit""",
            {"as_of": as_of, "p": pattern, "names": names, "limit": limit},
        )
        return [r[0] for r in rows]

    def suppliers(self) -> list[tuple[str, str]]:
        """Every supplier account in the data or the reference file (existence is not
        as_of-sensitive). Group = first 4 digits when the account has no PO lines."""
        rows = self.query("SELECT DISTINCT supplier, supplier_group FROM lines")
        groups = {r[0]: r[1] for r in rows}
        for account in self.supplier_names:
            groups.setdefault(account, account[:4])
        return sorted(groups.items())

    def items(self, q: str, limit: int) -> list[str]:
        pattern = _like_pattern(q)
        described = [k for k, v in self.item_descriptions.items() if q.lower() in v.lower()]
        rows = self.query(
            r"""SELECT DISTINCT item FROM lines
               WHERE lower(item) LIKE $p ESCAPE '\' OR item IN (SELECT unnest($d::VARCHAR[]))
               ORDER BY item LIMIT $limit""",
            {"p": pattern, "d": described, "limit": limit},
        )
        return [r[0] for r in rows]


# Supply → demand links for the lines in CTE `sel`, as of $as_of (generic source/confidence).
_LINKS_SQL = f"""
    SELECT sel.key, c.production_order AS prod_order, c.a AS pa, c.s AS ps, c.n AS pn,
           min(c.d_needed) AS d_needed, sum(c.qty_required) AS qty,
           '{IMPACT_SOURCE}' AS source, '{IMPACT_CONFIDENCE}' AS confidence
    FROM sel
    JOIN production_components c ON c.component = sel.item
         AND c.d_needed BETWEEN sel.d_order AND sel.d_original + INTERVAL {IMPACT_WINDOW_DAYS} DAY
         AND (c.d_issued IS NULL OR c.d_issued > $as_of)
    JOIN prod_headers h ON h.a = c.a AND h.s = c.s AND h.n = c.n AND h.d_order <= $as_of
    GROUP BY sel.key, c.production_order, c.a, c.s, c.n"""

# Customer lines served by those production orders, not yet shipped at $as_of.
_CUSTOMER_SQL = f"""
    SELECT l.key, l.prod_order, ch.customer_line, ch.customer, ch.d_requested, ch.d_confirmed,
           coalesce(ch.d_confirmed, ch.d_requested) AS due
    FROM ({_LINKS_SQL}) l
    JOIN prod_customer_chain ch ON ch.a = l.pa AND ch.s = l.ps AND ch.n = l.pn
    WHERE ch.customer_line IS NOT NULL AND (ch.d_shipped IS NULL OR ch.d_shipped > $as_of)"""


def _facts(row: tuple[Any, ...], emails: tuple[EmailFact, ...]) -> LineFacts:
    (
        _key, a, s, n, r, order_code, supplier, group, item, qty, price, warehouse, closed_flag,
        d_order, d_original, d_due, d_first_receipt, d_received, score, prod, cust, cust_due,
        late_rate, n_received,
    ) = row  # fmt: skip
    return LineFacts(
        a=a,
        s=s,
        n=n,
        r=r,
        order_code=order_code,
        supplier=supplier,
        supplier_group=group or supplier[:4],
        item=item,
        qty=float(qty or 0),
        price=None if price is None else float(price),
        warehouse=warehouse,
        closed_flag=closed_flag or "",
        d_order=d_order,
        d_original=d_original,
        d_due=d_due,
        d_first_receipt=d_first_receipt,
        d_received=d_received,
        emails=emails,
        score=None if score is None else float(score),
        prod_orders=int(prod),
        customer_lines=int(cust),
        earliest_customer_due=cust_due,
        supplier_late_rate=None if late_rate is None else float(late_rate),
        supplier_received=int(n_received),
    )


def _like_pattern(q: str) -> str:
    r"""Case-folded `%q%` with LIKE wildcards in `q` escaped (pair with ESCAPE '\')."""
    escaped = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
