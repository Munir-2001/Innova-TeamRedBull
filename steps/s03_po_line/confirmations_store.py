# Step 3 · PO line: the confirmations store: order-confirmation readings and their checks
#   against the PO, insert-only.
# Input -> output: a `ConfirmationReading` per email, or one checked document ->
#   confirmations.duckdb tables confirmation_readings, confirmation_checks; reads for the
#   nightly step and the API.
# Called by: s03_po_line/confirmations_nightly.py, innova_agent/api/confirmations.py,
#   innova_agent/confirmations_cli.py.
"""The confirmations store (`<stores.root>/confirmations.duckdb`), one of our own per-domain
stores next to mail, readings and catalog. Insert-only, versioned by numbered migrations
(`steps/shared/stores/core.py`); never an original.

- `confirmation_readings`: the PDF reader's reading of one email (`steps/confirmations/read.py`,
  `ConfirmationReading` as JSON), keyed by (email_id, model, prompt_version). `email_id` is the
  mail store's key. `source` says how it came in (`import` from a reading file, `reader` from
  the reader itself); `synthetic` marks generated data for the machine lock.
- `confirmation_checks`: one row per document of a reading, compared with its PO under one
  version of the rules (`check_version`): status, reason, the PO found, the verdict, the fields
  that differ, and the check's result as JSON (differences with PO and confirmed values). First
  write wins: a rerun of the same version adds nothing; a new version is stored beside the old.

The class exposes inserts and reads only. No email text is stored here: a reading holds the
values the reader found on the PDF (codes, quantities, prices, dates), never the email body.
"""

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from steps.confirmations.read import ConfirmationReading
from steps.shared.stores.core import (
    MigrationError,
    load_migrations,
    open_read_only,
    open_store,
    store_version,
    table_counts,
)

NAME = "confirmations"
FILE = "confirmations.duckdb"
MIGRATIONS = Path(__file__).parent / "migrations" / "confirmations"
TABLES = ["confirmation_readings", "confirmation_checks"]
READING_COLUMNS = [
    "email_id",
    "model",
    "prompt_version",
    "sent_date",
    "status",
    "n_documents",
    "reading_json",
    "source",
    "synthetic",
]
CHECK_COLUMNS = [
    "email_id",
    "model",
    "prompt_version",
    "doc_index",
    "check_version",
    "sent_date",
    "status",
    "reason",
    "po_a",
    "po_s",
    "po_n",
    "po_number",
    "supplier",
    "verdict",
    "severity",
    "fields",
    "n_mismatches",
    "n_ok",
    "n_unknown",
    "result_json",
    "notes",
    "run_id",
    "package_export_date",
    "synthetic",
]
ReadingId = tuple[str, str, str]  # (email_id, model, prompt_version)
Row = dict[str, Any]


def _insert_sql(table: str, columns: list[str]) -> str:
    marks = ", ".join("?" for _ in columns)
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})"  # noqa: S608


class ConfirmationsStore:
    def __init__(self, path: Path) -> None:
        self._con = open_store(path, NAME, MIGRATIONS)

    @classmethod
    def read_only(cls, path: Path) -> "ConfirmationsStore":
        """A reader's store: never created or migrated; refused when its schema is behind."""
        con = open_read_only(path)
        latest = len(load_migrations(MIGRATIONS))
        if store_version(con, NAME) != latest:
            con.close()
            raise MigrationError(f"confirmations store is not at schema version {latest}")
        store = cls.__new__(cls)
        store._con = con
        return store

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "ConfirmationsStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # --- readings -------------------------------------------------------------------------

    def insert_reading(
        self,
        email_id: str,
        sent_date: date,
        reading: ConfirmationReading,
        *,
        source: str,
        synthetic: bool,
    ) -> bool:
        """Store one reading; False (nothing written) when this email already has a reading of
        the same model and prompt: first copy wins."""
        key = [email_id, reading.model, reading.prompt_version]
        if self._exists(
            "SELECT 1 FROM confirmation_readings "
            "WHERE email_id = ? AND model = ? AND prompt_version = ?",
            key,
        ):
            return False
        row = [
            *key,
            sent_date,
            reading.status,
            len(reading.documents),
            reading.model_dump_json(),
            source,
            synthetic,
        ]
        self._con.execute(_insert_sql("confirmation_readings", READING_COLUMNS), row)
        return True

    def readings_until(self, as_of: date) -> list[tuple[ReadingId, date, ConfirmationReading]]:
        """Every stored reading of an email sent on or before `as_of`, in send order."""
        rows = self._con.execute(
            "SELECT email_id, model, prompt_version, sent_date, reading_json "
            "FROM confirmation_readings WHERE sent_date <= ? "
            "ORDER BY sent_date, email_id, model, prompt_version",
            [as_of],
        ).fetchall()
        return [
            ((e, m, p), d, ConfirmationReading.model_validate_json(raw)) for e, m, p, d, raw in rows
        ]

    def read_email_ids(self) -> set[str]:
        """Emails with at least one stored reading (any model or prompt)."""
        rows = self._con.execute("SELECT DISTINCT email_id FROM confirmation_readings").fetchall()
        return {r[0] for r in rows}

    # --- checks ---------------------------------------------------------------------------

    def checked(self, check_version: str) -> set[ReadingId]:
        """Readings with checks stored under `check_version`."""
        rows = self._con.execute(
            "SELECT DISTINCT email_id, model, prompt_version FROM confirmation_checks "
            "WHERE check_version = ?",
            [check_version],
        ).fetchall()
        return {(e, m, p) for e, m, p in rows}

    def insert_checks(self, rows: Sequence[Row]) -> None:
        """The checks of ONE reading, in one transaction (a crash leaves the reading unchecked,
        so the next run checks it again)."""
        if not rows:
            return
        keys = {(r["email_id"], r["model"], r["prompt_version"], r["check_version"]) for r in rows}
        if len(keys) != 1:
            raise ValueError("insert_checks takes the documents of one reading and version")
        self._con.begin()
        try:
            self._con.executemany(
                _insert_sql("confirmation_checks", CHECK_COLUMNS),
                [[r.get(c) for c in CHECK_COLUMNS] for r in rows],
            )
        except BaseException:
            self._con.rollback()
            raise
        self._con.commit()

    def latest_checks(self, as_of: date, check_version: str) -> list[Row]:
        """Per email sent on or before `as_of`, the checks of its newest reading (by insertion,
        then model and prompt) under `check_version`, every document, in send order (newest
        first)."""
        cur = self._con.execute(
            """
            WITH latest AS (
              SELECT email_id, model, prompt_version FROM (
                SELECT email_id, model, prompt_version, row_number() OVER (
                  PARTITION BY email_id
                  ORDER BY inserted_at DESC, model DESC, prompt_version DESC) AS pick
                FROM confirmation_readings WHERE sent_date <= ?)
              WHERE pick = 1)
            SELECT c.* EXCLUDE (checked_at)
            FROM confirmation_checks c JOIN latest l USING (email_id, model, prompt_version)
            WHERE c.check_version = ? AND c.sent_date <= ?
            ORDER BY c.sent_date DESC, c.email_id, c.doc_index
            """,
            [as_of, check_version, as_of],
        )
        names = [d[0] for d in cur.description or []]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    def synthetic(self) -> bool | None:
        """True when every stored row is generated data, False when any is real, None when the
        store is empty (nothing to open)."""
        row = self._con.execute(
            "SELECT count(*), bool_and(synthetic) FROM ("
            "SELECT synthetic FROM confirmation_readings "
            "UNION ALL SELECT synthetic FROM confirmation_checks)"
        ).fetchone()
        if row is None or not row[0]:
            return None
        return bool(row[1])

    def counts(self) -> dict[str, int]:
        return table_counts(self._con, TABLES)

    def _exists(self, sql: str, params: Sequence[Any]) -> bool:
        return self._con.execute(sql, params).fetchone() is not None


def result_from_json(raw: str | None) -> dict[str, Any]:
    """A stored check result (empty when the document was not compared)."""
    if not raw:
        return {}
    loaded = json.loads(raw)
    return loaded if isinstance(loaded, dict) else {}
