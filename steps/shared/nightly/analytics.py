# Shared (steps 1, 6, 7, 10): builds the app's analytics store next to the night's package.
# Input -> output: contract package -> innova_analytics.duckdb + emails/ + model/ + MANIFEST.json.
# Called by: innova_agent/nightly/runner.py (every night that builds a package, before the switch).
"""The analytics store, derived from the contract package of the night.

The web's top bar, Orders at risk, Customer deliveries and search read the analytics store
(`innova_agent.readmodel.store`, layout of `docs/reference/data-dictionary.md` §1), while the
nightly export writes only `contract/`. This step writes the store into the same package folder,
so `<output_root>/current` holds both and the app needs nothing else. The package is never
changed; the store is written beside it before `current` is switched.

Derivation (deterministic SQL over the package; nothing dated after it is invented):
- `po_lines`, `production_orders`, `production_components`: the contract tables (same columns).
- `prod_customer_chain`: production_orders + prod_to_customer + customer_lines (as-built link);
  `prod_due` is the planned completion `d_original`; the end-state lateness columns stay null.
- `emails/emails`, `email_annotations`, `email_llm_notes`: one row per `delay_events` email
  (its first line): sent at noon of `sent_date`, direction from `sender_role`, event, reason
  and new date. No subject, sender or body.
- `emails/email_order_links`: one row per linked delay-event line (`items` = its item,
  `confidence` = `match_confidence`).
- `model/predictions_test`: the honest `risk_scores` set with `scored_on` = its as_of, so the
  store reads only the scores known at as_of.
- `MANIFEST.json`: `synthetic` and `export_date` of the package.
"""

import json
from pathlib import Path
from typing import Any

import duckdb

from innova_agent.readmodel.store import ANALYTICS_DB, EMAIL_FILES, MANIFEST, PREDICTIONS_FILE
from steps.shared.contract import schema as cs
from steps.shared.data.base import HONEST_SET

# Ids that are not integers (the contract's email_id is text) get one above this, by rank.
TEXT_ID_BASE = 1_000_000_000_000
NOON = "INTERVAL 12 HOUR"

_STORE_TABLES = ("po_lines", "production_orders", "production_components")

_CHAIN_SQL = """
    SELECT p.order_code AS prod_order, p.a, p.s, p.n, p.r, p.item AS product, p.subcontracted,
           p.d_original AS prod_due, p.d_completed,
           NULL::BIGINT AS prod_days_late, NULL::BOOLEAN AS prod_late7,
           NULL::BIGINT AS n_components, NULL::BIGINT AS n_components_late_supply,
           NULL::BIGINT AS max_days_component_late, NULL::VARCHAR AS late_suppliers,
           c.order_code AS customer_line, c.customer, c.d_requested, c.d_confirmed, c.d_shipped,
           NULL::BIGINT AS cust_days_late_vs_requested,
           NULL::BIGINT AS cust_days_late_vs_confirmed,
           NULL::BOOLEAN AS cust_late7_requested, NULL::BOOLEAN AS cust_late7_confirmed
    FROM production_orders p
    LEFT JOIN prod_to_customer t ON t.a = p.a AND t.s = p.s AND t.n = p.n AND t.r = p.r
    LEFT JOIN customer_lines c ON c.a = t.ic_a AND c.n = t.ic_n AND c.r = t.ic_r
    ORDER BY p.a, p.s, p.n, p.r, customer_line
"""

# One row per email: the first line of its delay events, with an integer id.
_FIRST_LINE_SQL = f"""
    CREATE TEMP TABLE first_line AS
    SELECT coalesce(try_cast(email_id AS BIGINT),
                    {TEXT_ID_BASE} + dense_rank() OVER (ORDER BY email_id)) AS id, *
    FROM delay_events
    QUALIFY row_number() OVER (PARTITION BY email_id ORDER BY line_no) = 1
"""  # noqa: S608 - constants only

_EMAIL_SQL = {
    "emails": f"""
        SELECT id AS email_id, NULL::VARCHAR AS message_id, email_id AS thread_id,
               sent_date::TIMESTAMP + {NOON} AS sent_at, NULL::VARCHAR AS subject,
               NULL::VARCHAR AS body
        FROM first_line ORDER BY id""",  # noqa: S608 - constants only
    "email_annotations": f"""
        SELECT id AS email_id, email_id AS thread_id, sent_date::TIMESTAMP + {NOON} AS sent_at,
               CASE WHEN sender_role = 'internal' THEN 'innova_to_supplier'
                    WHEN sender_role IN ('supplier', 'forwarder') THEN 'supplier_to_innova'
                    ELSE 'other' END AS direction,
               supplier_tag, event_type, reason_category
        FROM first_line ORDER BY id""",  # noqa: S608 - constants only
    "email_llm_notes": f"""
        SELECT id AS email_id, event_type, reason_category, NULL::VARCHAR AS reason_summary,
               new_date AS new_delivery_date,
               CASE affects_delivery WHEN true THEN 'yes' WHEN false THEN 'no' END
                   AS affects_delivery,
               sent_date::TIMESTAMP + {NOON} AS processed_at
        FROM first_line ORDER BY id""",  # noqa: S608 - constants only
    "email_order_links": """
        SELECT f.id AS email_id, f.email_id AS thread_id, d.a, d.s, d.n, d.item AS items,
               d.match_level AS method, d.match_confidence AS confidence
        FROM delay_events d JOIN first_line f ON f.email_id = d.email_id
        WHERE d.a IS NOT NULL AND d.n IS NOT NULL
        ORDER BY f.id, d.line_no""",
}

_PREDICTIONS_SQL = f"""
    SELECT a, s, n, r, p_late AS p_late_order_time, as_of AS scored_on
    FROM risk_scores WHERE scored_by = '{HONEST_SET}'
    ORDER BY a, s, n, r, as_of
"""  # noqa: S608 - constants only


def _quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _copy(con: duckdb.DuckDBPyConnection, sql: str, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({sql}) TO {_quote(target)} (FORMAT parquet)")
    count = f"SELECT count(*) FROM read_parquet({_quote(target)})"  # noqa: S608 - quoted path
    row = con.execute(count).fetchone()
    return int(row[0]) if row else 0


def build_store(package: Path) -> dict[str, Any]:
    """Write the analytics store into `package` (a new package folder) from its `contract/`."""
    contract = package / cs.CONTRACT_DIR
    manifest = json.loads((contract / cs.MANIFEST).read_text("utf-8"))
    counts: dict[str, Any] = {}
    con = duckdb.connect(":memory:")
    try:
        for spec in cs.TABLES:
            path = contract / spec.file
            if path.is_file():
                source = f"read_parquet({_quote(path)})"
                con.execute(f"CREATE VIEW {spec.name} AS SELECT * FROM {source}")  # noqa: S608
        if not (contract / cs.RISK_SCORES.file).is_file():
            con.execute(
                "CREATE VIEW risk_scores AS SELECT NULL::DATE AS as_of, NULL AS a, NULL AS s, "
                "NULL AS n, NULL AS r, NULL::DOUBLE AS p_late, NULL AS scored_by WHERE false"
            )
        store = package / ANALYTICS_DB
        store.unlink(missing_ok=True)
        con.execute(f"ATTACH {_quote(store)} AS store")
        for name in _STORE_TABLES:
            con.execute(f"CREATE TABLE store.{name} AS SELECT * FROM {name}")  # noqa: S608
        con.execute(f"CREATE TABLE store.prod_customer_chain AS {_CHAIN_SQL}")
        con.execute("DETACH store")
        counts["prod_customer_chain"] = _count(store, "prod_customer_chain")
        con.execute(_FIRST_LINE_SQL)
        for name, sql in _EMAIL_SQL.items():
            counts[name] = _copy(con, sql, package / EMAIL_FILES[name])
        counts["predictions"] = _copy(con, _PREDICTIONS_SQL, package / PREDICTIONS_FILE)
    finally:
        con.close()
    store_manifest = {
        "synthetic": manifest["synthetic"],
        "export_date": manifest["export_date"],
        "source": "nightly-analytics (derived from contract/)",
        "counts": counts,
    }
    (package / MANIFEST).write_text(json.dumps(store_manifest, indent=2) + "\n", encoding="utf-8")
    return counts


def _count(store: Path, table: str) -> int:
    with duckdb.connect(str(store), read_only=True) as con:
        row = con.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608 - fixed name
    return int(row[0]) if row else 0
