# Step 2 · Delay event: the extraction store: a DuckDB file keyed by message-id, insert-only.
# Input -> output: readings -> extract.duckdb tables.
# Called by: s02_delay_event/extract.py.
"""The extraction store: a DuckDB file, insert-only, keyed by message-id (as silver's
`email_llm_v3.duckdb`: rows are never updated or deleted).

- `extract_runs`: one row per attempt (`status` ok | failed, `error` = a reason code, never text
  from the email). Primary key (message_id, attempt). `truncated` = the body was cut,
  `pdf_truncated` = a PDF was cut; `prompt_chars` / `prompt_tokens` = the prompt's size (tokens as
  Ollama counts them), `ctx_full` = prompt + answer reached `num_ctx` (Ollama may have cut it).
  Columns added later are added to an older store on open.
- `extract_lines`: one row per extracted line of a successful reading, cleaned and linked
  (the delay-event candidates). Primary key (message_id, line_no).
- `link_candidates`: every candidate PO line per extracted line, rank 1 = the pick. Primary key
  (message_id, line_no, a, s, n, r).
- view `delay_events_v`: the usable lines (confirmed new date, high/medium link), as silver's
  `delay_events` line-level rows.

The class exposes inserts only; one email = one transaction, so a crash loses at most the
email being read, and the primary keys reject a second write of the same row.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb

DDL = """
CREATE TABLE IF NOT EXISTS extract_runs (
  run_id TEXT NOT NULL, message_id TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL,
  error TEXT, model TEXT, prompt_version TEXT, sent_date DATE, thread_id TEXT, truncated BOOLEAN,
  event_type TEXT, sender_role TEXT, affects_delivery BOOLEAN, reason_category TEXT,
  reason_summary TEXT, order_numbers TEXT, supplier_refs TEXT, proposed_date DATE,
  confidence TEXT, n_lines INTEGER, dates_nulled INTEGER, n_candidates INTEGER, raw_json TEXT,
  seconds DOUBLE, processed_at TIMESTAMP DEFAULT current_timestamp,
  PRIMARY KEY (message_id, attempt));
ALTER TABLE extract_runs ADD COLUMN IF NOT EXISTS pdf_truncated BOOLEAN;
ALTER TABLE extract_runs ADD COLUMN IF NOT EXISTS prompt_chars INTEGER;
ALTER TABLE extract_runs ADD COLUMN IF NOT EXISTS prompt_tokens INTEGER;
ALTER TABLE extract_runs ADD COLUMN IF NOT EXISTS ctx_full BOOLEAN;
CREATE TABLE IF NOT EXISTS extract_lines (
  run_id TEXT NOT NULL, message_id TEXT NOT NULL, line_no INTEGER NOT NULL, sent_date DATE,
  event_type TEXT, sender_role TEXT, reason_category TEXT, affects_delivery BOOLEAN,
  order_number_raw TEXT, order_number TEXT, order_n INTEGER, order_years TEXT, item TEXT,
  item_raw TEXT, item_fix TEXT, supplier_item_code TEXT, quantity DOUBLE, unit TEXT,
  qty_status TEXT, old_date DATE, new_date_model DATE, new_date DATE, date_status TEXT,
  new_date_weekend BOOLEAN, date_kind TEXT, qty_now DOUBLE, date_now DATE, qty_later DOUBLE,
  date_later DATE, split_status TEXT, event_scope TEXT, a TEXT, s TEXT, n TEXT, r TEXT,
  po_supplier TEXT, po_qty DOUBLE, d_order DATE, d_original DATE, n_candidates INTEGER,
  po_after_email BOOLEAN, match_level TEXT, match_confidence TEXT,
  slip_days_vs_original INTEGER, qty_scope TEXT, qty_used DOUBLE, usable BOOLEAN NOT NULL,
  PRIMARY KEY (message_id, line_no));
CREATE TABLE IF NOT EXISTS link_candidates (
  run_id TEXT NOT NULL, message_id TEXT NOT NULL, line_no INTEGER NOT NULL,
  rank INTEGER NOT NULL, a TEXT NOT NULL, s TEXT NOT NULL, n TEXT NOT NULL, r TEXT NOT NULL,
  po_supplier TEXT, po_qty DOUBLE, d_order DATE, d_original DATE, match_level TEXT,
  match_confidence TEXT, n_at_level INTEGER, llm_order_hit BOOLEAN, main_supplier BOOLEAN,
  qty_hit BOOLEAN, po_after_email BOOLEAN, picked BOOLEAN NOT NULL,
  PRIMARY KEY (message_id, line_no, a, s, n, r));
CREATE OR REPLACE VIEW delay_events_v AS SELECT * FROM extract_lines WHERE usable;
"""

RUN_COLUMNS = [
    "run_id",
    "message_id",
    "attempt",
    "status",
    "error",
    "model",
    "prompt_version",
    "sent_date",
    "thread_id",
    "truncated",
    "pdf_truncated",
    "prompt_chars",
    "prompt_tokens",
    "ctx_full",
    "event_type",
    "sender_role",
    "affects_delivery",
    "reason_category",
    "reason_summary",
    "order_numbers",
    "supplier_refs",
    "proposed_date",
    "confidence",
    "n_lines",
    "dates_nulled",
    "n_candidates",
    "raw_json",
    "seconds",
]
LINE_COLUMNS = [
    "run_id",
    "message_id",
    "line_no",
    "sent_date",
    "event_type",
    "sender_role",
    "reason_category",
    "affects_delivery",
    "order_number_raw",
    "order_number",
    "order_n",
    "order_years",
    "item",
    "item_raw",
    "item_fix",
    "supplier_item_code",
    "quantity",
    "unit",
    "qty_status",
    "old_date",
    "new_date_model",
    "new_date",
    "date_status",
    "new_date_weekend",
    "date_kind",
    "qty_now",
    "date_now",
    "qty_later",
    "date_later",
    "split_status",
    "event_scope",
    "a",
    "s",
    "n",
    "r",
    "po_supplier",
    "po_qty",
    "d_order",
    "d_original",
    "n_candidates",
    "po_after_email",
    "match_level",
    "match_confidence",
    "slip_days_vs_original",
    "qty_scope",
    "qty_used",
    "usable",
]
CANDIDATE_COLUMNS = [
    "run_id",
    "message_id",
    "line_no",
    "rank",
    "a",
    "s",
    "n",
    "r",
    "po_supplier",
    "po_qty",
    "d_order",
    "d_original",
    "match_level",
    "match_confidence",
    "n_at_level",
    "llm_order_hit",
    "main_supplier",
    "qty_hit",
    "po_after_email",
    "picked",
]

Row = dict[str, Any]


def _insert_sql(table: str, columns: list[str]) -> str:
    marks = ", ".join("?" for _ in columns)
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})"  # noqa: S608


class ExtractionStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = duckdb.connect(str(path))
        self._con.execute(DDL)

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "ExtractionStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def done_ids(self) -> set[str]:
        """Message-ids with a successful reading: never read again."""
        rows = self._con.execute(
            "SELECT DISTINCT message_id FROM extract_runs WHERE status = 'ok'"
        ).fetchall()
        return {r[0] for r in rows}

    def attempts(self) -> dict[str, int]:
        rows = self._con.execute(
            "SELECT message_id, max(attempt) FROM extract_runs GROUP BY 1"
        ).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def insert_reading(self, run: Row, lines: Sequence[Row], candidates: Sequence[Row]) -> None:
        """One email's successful reading, all rows in one transaction."""
        self._con.begin()
        try:
            self._insert("extract_runs", RUN_COLUMNS, [run])
            self._insert("extract_lines", LINE_COLUMNS, lines)
            self._insert("link_candidates", CANDIDATE_COLUMNS, candidates)
        except BaseException:
            self._con.rollback()
            raise
        self._con.commit()

    def insert_failure(self, run: Row) -> None:
        self._insert("extract_runs", RUN_COLUMNS, [run])

    def _insert(self, table: str, columns: list[str], rows: Sequence[Row]) -> None:
        if rows:
            self._con.executemany(
                _insert_sql(table, columns), [[row.get(c) for c in columns] for row in rows]
            )

    def counts(self) -> dict[str, int]:
        out = {}
        for table in ("extract_runs", "extract_lines", "link_candidates", "delay_events_v"):
            result = self._con.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
            out[table] = int(result[0]) if result else 0
        return out
