"""Regenerate the aggregated results pack (results/*.csv, results/*.json) from $DATA_DIR.

Reads the Innova analytics store (innova_analytics.duckdb, tables/*.parquet, emails/*.parquet,
model/*) strictly READ-ONLY and writes aggregates only: supplier account IDs, item codes, counts,
rates and day counts. Never email text, LLM summaries, people or company names, email addresses,
prices or spend (enforced by `assert_shareable`).

Usage (from the repo root, with the agent environment that has duckdb):
    uv run --project system/agent python system/silver/export_results.py \
        --data-dir "$DATA_DIR" --out results
    uv run --project system/agent python system/silver/export_results.py \
        --data-dir "$DATA_DIR" --check results

--check compares a freshly computed pack with an existing one and exits 1 on a mismatch.
Tables whose rows tie on the sort key are compared as row sets (DuckDB does not fix the
order of ties). Files in SNAPSHOT_FILES depend on the local-LLM run, which may still be in
progress; a mismatch there is reported as drift, not as an error.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import duckdb

# The model artefacts are copied unchanged from $DATA_DIR/model.
MODEL_FILES: dict[str, str] = {
    "model_metrics.json": "metrics.json",
    "model_importance_order_time.csv": "importance_order_time.csv",
    "model_importance_order_time_supplier_id.csv": "importance_order_time_supplier_id.csv",
    "model_importance_with_emails.csv": "importance_with_emails.csv",
}

# Parquet sources, registered under these names so every query below is a fixed string.
PARQUET_SOURCES: dict[str, str] = {
    "prod_customer_chain": "tables/prod_customer_chain.parquet",
    "email_order_links": "emails/email_order_links.parquet",
    "po_email_features": "emails/po_email_features.parquet",
    "email_llm_notes": "emails/email_llm_notes.parquet",
}

SNAPSHOT_FILES = frozenset({"llm_reason_mix_change_emails.csv"})
UNORDERED_TIES = frozenset({"supplier_scorecard.csv", "supplier_item_leadtimes.csv"})

# Column names that must never appear in a shareable file.
FORBIDDEN_COLUMNS = re.compile(
    r"price|value|spend|cost|amount|subject|body|sender|recipient|email_address|name|summary"
    r"|quote|text",
    re.IGNORECASE,
)
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.IGNORECASE)

# Late = received more than 7 days after the reference date (flags precomputed by the pipeline).
QUERIES: dict[str, str] = {
    # total_value (spend) exists in supplier_scorecard and is deliberately left out.
    "supplier_scorecard.csv": """
        SELECT supplier, supplier_group, lines, received_lines, items,
               pct_late_vs_original, pct_late_vs_due, median_days_late, p90_days_late,
               pct_date_changed, pct_partial, median_lt_planned, median_lt_actual
        FROM supplier_scorecard
        ORDER BY lines DESC, received_lines DESC, supplier""",
    "supplier_item_leadtimes.csv": """
        SELECT supplier, item, received_lines, median_lt_planned, median_lt_actual,
               p80_lt_actual, lt_gap_days, pct_late
        FROM supplier_item_leadtimes
        ORDER BY received_lines DESC, supplier, item""",
    "supplier_group_summary.csv": """
        SELECT supplier_group, count(DISTINCT supplier) suppliers, count(*) lines,
               round(avg(late_vs_original::INT) FILTER (WHERE received) * 100, 1)
                   pct_late7_vs_original,
               round(avg(late_vs_due::INT) FILTER (WHERE received) * 100, 1) pct_late7_vs_due,
               median(lt_planned_days) median_lt_planned,
               median(lt_actual_days) FILTER (WHERE received) median_lt_actual,
               round(avg(date_changed::INT) * 100, 1) pct_date_changed
        FROM po_lines GROUP BY supplier_group ORDER BY lines DESC, supplier_group""",
    "po_lateness_by_month.csv": """
        SELECT strftime(d_order, '%Y-%m') order_month, count(*) n_lines,
               round(avg(late_vs_original::INT) FILTER (WHERE received) * 100, 1)
                   pct_late7_vs_original,
               median(days_late_vs_original) FILTER (WHERE received) median_days_late
        FROM po_lines GROUP BY order_month ORDER BY order_month""",
    "customer_lateness_by_month.csv": """
        SELECT strftime(d_order, '%Y-%m') order_month, count(*) n_lines,
               round(avg((days_late_vs_requested <= 0)::INT) FILTER (WHERE shipped) * 100, 1)
                   pct_on_time_vs_requested,
               round(avg(late_vs_confirmed::INT) FILTER (WHERE shipped) * 100, 1)
                   pct_late7_vs_confirmed
        FROM customer_lines GROUP BY order_month ORDER BY order_month""",
    "po_data_issues.csv": """
        SELECT issue, count(*) n_lines FROM po_errors
        WHERE issue <> 'missing original date'
        GROUP BY issue ORDER BY n_lines DESC, issue""",
    "impact_chain_summary.csv": """
        SELECT subcontracted, n_components_late_supply > 0 has_late_component,
               count(*) production_orders,
               round(avg(prod_late7::INT) * 100, 1) pct_prod_late7,
               round(avg(cust_late7_confirmed::INT) * 100, 1) pct_customer_late7_vs_confirmed
        FROM prod_customer_chain
        GROUP BY ALL ORDER BY subcontracted, has_late_component""",
    "email_link_coverage.csv": """
        SELECT method, confidence, count(DISTINCT email_id) n_emails
        FROM email_order_links
        GROUP BY ALL ORDER BY n_emails DESC, method, confidence""",
    "email_signals_vs_lateness.csv": """
        SELECT CASE WHEN n_delay_notices > 0 THEN 'supplier delay notice'
                    WHEN n_solicitations_by_innova > 0 THEN 'innova chased'
                    WHEN n_emails > 0 THEN 'other linked emails'
                    ELSE 'no linked email' END signal,
               count(*) n_lines,
               round(avg(late_vs_original::INT) * 100, 1) pct_late7,
               median(days_late_vs_original) median_days_late
        FROM po_email_features WHERE d_received IS NOT NULL
        GROUP BY signal ORDER BY n_lines, signal""",
    "llm_event_mix.csv": """
        SELECT event_type, count(*) n_emails FROM email_llm_notes
        WHERE event_type IS NOT NULL
        GROUP BY event_type ORDER BY n_emails DESC, event_type""",
    # Supplier emails that change the plan (team docs: "delay / new date / partial").
    "llm_reason_mix_change_emails.csv": """
        SELECT reason_category, count(*) n_emails FROM email_llm_notes
        WHERE event_type IN ('delay_notice', 'new_delivery_date', 'partial_delivery')
          AND reason_category IS NOT NULL
        GROUP BY reason_category ORDER BY n_emails DESC, reason_category""",
}


def format_cell(value: object) -> str:
    """CSV text for one value: empty for NULL, lower-case booleans, Python repr for numbers."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def to_csv(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows([format_cell(v) for v in row] for row in rows)
    return buffer.getvalue()


def assert_shareable(filename: str, header: Sequence[str], text: str) -> None:
    """Refuse output that could carry prices, spend, email text, names or email addresses."""
    bad = [h for h in header if h and FORBIDDEN_COLUMNS.search(h)]
    if bad:
        raise ValueError(f"{filename}: forbidden column(s) {bad}")
    if EMAIL_PATTERN.search(text):
        raise ValueError(f"{filename}: looks like it contains an email address")


def open_store(data_dir: Path) -> duckdb.DuckDBPyConnection:
    db = data_dir / "innova_analytics.duckdb"
    if not db.is_file():
        raise FileNotFoundError(f"{db} not found: point --data-dir at the Innova data folder")
    return duckdb.connect(str(db), read_only=True)


def build_pack(data_dir: Path) -> dict[str, str]:
    """Compute every file of the pack in memory: {filename: text}."""
    pack: dict[str, str] = {}
    con = open_store(data_dir)
    try:
        for name, relative in PARQUET_SOURCES.items():
            con.register(name, con.read_parquet(str(data_dir / relative)))
        for filename, sql in QUERIES.items():
            cursor = con.execute(sql)
            header = [d[0] for d in cursor.description]
            text = to_csv(header, cursor.fetchall())
            assert_shareable(filename, header, text)
            pack[filename] = text
    finally:
        con.close()
    for out_name, src_name in MODEL_FILES.items():
        text = (data_dir / "model" / src_name).read_text(encoding="utf-8")
        if out_name.endswith(".json"):
            json.loads(text)  # must be valid JSON
        assert_shareable(
            out_name, next(csv.reader(io.StringIO(text))) if out_name.endswith(".csv") else [], text
        )
        pack[out_name] = text
    return pack


def write_pack(pack: dict[str, str], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in sorted(pack.items()):
        (out_dir / name).write_text(text, encoding="utf-8")


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def same_content(name: str, expected: str, actual: str) -> bool:
    if name in UNORDERED_TIES:
        exp, act = _rows(expected), _rows(actual)
        return exp[:1] == act[:1] and sorted(exp[1:]) == sorted(act[1:])
    return expected == actual


def check_pack(pack: dict[str, str], existing: Path, report: Callable[[str], None] = print) -> bool:
    """Compare a computed pack with files on disk.

    True when everything matches; snapshot files may drift.
    """
    ok = True
    for name in sorted(pack):
        path = existing / name
        if not path.is_file():
            report(f"MISSING {name}")
            ok = False
        elif same_content(name, path.read_text(encoding="utf-8"), pack[name]):
            report(f"OK      {name}")
        elif name in SNAPSHOT_FILES:
            report(f"DRIFT   {name} (depends on the local-LLM run; not an error)")
        else:
            report(f"DIFF    {name}")
            ok = False
    return ok


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=None, help="defaults to $DATA_DIR")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--out", type=Path, help="write the pack here (README.md is left untouched)"
    )
    target.add_argument(
        "--check", type=Path, help="compare with an existing pack, exit 1 on mismatch"
    )
    args = parser.parse_args(argv)
    data_dir = args.data_dir or (
        Path(os.environ["DATA_DIR"]) if os.environ.get("DATA_DIR") else None
    )
    if data_dir is None:
        parser.error("set --data-dir or $DATA_DIR")

    pack = build_pack(data_dir.expanduser())
    if args.check:
        return 0 if check_pack(pack, args.check) else 1
    write_pack(pack, args.out)
    print(f"wrote {len(pack)} files to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
