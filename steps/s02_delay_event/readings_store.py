# Step 2 · Delay event: the readings store: LLM readings keyed by provider, model and prompt.
# Input -> output: one reading (run row + cleaned lines) or an import batch -> readings.duckdb
#   tables reading_runs, reading_lines, import_batches; view readings_latest.
# Called by: innova_agent/originals_cli.py (`stores info`),
#   innova_agent/nightly/readings_import.py, extract.py (readings: v2).
"""The readings store (audit 5 §3 `readings`), insert-only, versioned by numbered migrations.

Unlike `store.py` (one reading per message-id, linked to PO lines), a message can be read by
several models side by side: every row is keyed by (message_id, provider, model,
prompt_version), so a fake-provider or test reading never marks the message done for another
model.

- `reading_runs`: one row per attempt (key + `attempt`). `status` ok | failed, `error` = a reason
  code, never text from the email; tokens in/out, cost and seconds; `batch_id` = the import
  batch the row came from (null for a live reading).
- `reading_lines`: the lines of a successful reading (key + `line_no`): the model's line fields
  and the cleaned fields (`clean.CleanLine`), without the link columns of `store.py`: linking
  to PO lines is a later step and changes with the package, the reading does not.
- `import_batches`: one row per one-off import (source file, its sha256, source run, rows).
- view `readings_latest`: per message and key, the newest successful attempt. A key has at most
  one successful reading (its lines' primary key enforces it); the caller picks the key with
  `latest(provider, model, prompt_version)`, one row per message.

The class exposes inserts and reads only; one reading = one transaction.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from steps.shared.stores.core import (
    MigrationError,
    load_migrations,
    open_read_only,
    open_store,
    store_version,
    table_counts,
)

NAME = "readings"
MIGRATIONS = Path(__file__).parent / "migrations" / "readings"
TABLES = ["reading_runs", "reading_lines", "import_batches", "readings_latest"]
KEY_COLUMNS = ["message_id", "provider", "model", "prompt_version"]
RUN_COLUMNS = [
    "run_id",
    *KEY_COLUMNS,
    "attempt",
    "status",
    "error",
    "batch_id",
    "sent_date",
    "thread_id",
    "truncated",
    "pdf_truncated",
    "prompt_chars",
    "prompt_tokens",
    "ctx_full",
    "tokens_in",
    "tokens_out",
    "cost",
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
    "raw_json",
    "seconds",
]
LINE_COLUMNS = [
    "run_id",
    *KEY_COLUMNS,
    "attempt",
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
]
BATCH_COLUMNS = ["batch_id", "source_file", "sha256", "source_run", "n_rows"]

Row = dict[str, Any]


@dataclass(frozen=True)
class ReadingKey:
    provider: str
    model: str
    prompt_version: str

    def params(self) -> list[str]:
        return [self.provider, self.model, self.prompt_version]


_KEY_WHERE = "provider = ? AND model = ? AND prompt_version = ?"


def _insert_sql(table: str, columns: list[str]) -> str:
    marks = ", ".join("?" for _ in columns)
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})"  # noqa: S608


class ReadingsStore:
    def __init__(self, path: Path) -> None:
        self._con = open_store(path, NAME, MIGRATIONS)

    @classmethod
    def read_only(cls, path: Path) -> "ReadingsStore":
        """A reader's store: never created or migrated; refused when its schema is behind."""
        con = open_read_only(path)
        latest = len(load_migrations(MIGRATIONS))
        if store_version(con, NAME) != latest:
            con.close()
            raise MigrationError(f"readings store is not at schema version {latest}: {path}")
        store = cls.__new__(cls)
        store._con = con
        return store

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "ReadingsStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def done_ids(self, key: ReadingKey) -> set[str]:
        """Message-ids with a successful reading for this provider, model and prompt."""
        rows = self._con.execute(
            f"SELECT DISTINCT message_id FROM reading_runs WHERE status = 'ok' AND {_KEY_WHERE}",  # noqa: S608
            key.params(),
        ).fetchall()
        return {r[0] for r in rows}

    def attempts(self, key: ReadingKey) -> dict[str, int]:
        rows = self._con.execute(
            f"SELECT message_id, max(attempt) FROM reading_runs WHERE {_KEY_WHERE} GROUP BY 1",  # noqa: S608
            key.params(),
        ).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def insert_reading(self, run: Row, lines: Sequence[Row]) -> None:
        """One successful reading and its lines, in one transaction."""
        if run.get("status") != "ok":
            raise ValueError("insert_reading takes a successful reading (status 'ok')")
        key_cols = [*KEY_COLUMNS, "run_id", "attempt"]
        for line in lines:
            if any(line.get(c) != run.get(c) for c in key_cols):
                raise ValueError("a line's key differs from its reading's key")
        self._con.begin()
        try:
            self._insert("reading_runs", RUN_COLUMNS, [run])
            self._insert("reading_lines", LINE_COLUMNS, lines)
        except BaseException:
            self._con.rollback()
            raise
        self._con.commit()

    def insert_failure(self, run: Row) -> None:
        if run.get("status") == "ok":
            raise ValueError("insert_failure takes a failed attempt")
        self._insert("reading_runs", RUN_COLUMNS, [run])

    def insert_import_batch(self, batch: Row) -> None:
        self._insert("import_batches", BATCH_COLUMNS, [batch])

    def has_import_batch(self, batch_id: str) -> bool:
        """True when this batch (the importer's id: source file, run and reading key) is stored."""
        row = self._con.execute(
            "SELECT 1 FROM import_batches WHERE batch_id = ? LIMIT 1", [batch_id]
        ).fetchone()
        return row is not None

    def latest(self, key: ReadingKey) -> list[Row]:
        """`readings_latest` for one key: one row per message, ordered by message-id."""
        cur = self._con.execute(
            f"SELECT * EXCLUDE (pick) FROM readings_latest WHERE {_KEY_WHERE} ORDER BY message_id",  # noqa: S608
            key.params(),
        )
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]

    def key_counts(self) -> dict[ReadingKey, int]:
        """Successful readings per key (`readings_latest`), over the whole store: counts only."""
        rows = self._con.execute(
            "SELECT provider, model, prompt_version, count(*) FROM readings_latest GROUP BY ALL"
        ).fetchall()
        return {ReadingKey(r[0], r[1], r[2]): int(r[3]) for r in rows}

    def reading(self, key: ReadingKey, message_id: str) -> Row | None:
        """The latest successful reading of one message under one key (`readings_latest`)."""
        cur = self._con.execute(
            f"SELECT * EXCLUDE (pick) FROM readings_latest WHERE {_KEY_WHERE} AND message_id = ?",  # noqa: S608
            [*key.params(), message_id],
        )
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row, strict=True)) if row else None

    def lines(self, key: ReadingKey, message_id: str) -> list[Row]:
        cur = self._con.execute(
            f"SELECT * FROM reading_lines WHERE {_KEY_WHERE} AND message_id = ? ORDER BY line_no",  # noqa: S608
            [*key.params(), message_id],
        )
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]

    def _insert(self, table: str, columns: list[str], rows: Sequence[Row]) -> None:
        if rows:
            self._con.executemany(
                _insert_sql(table, columns), [[row.get(c) for c in columns] for row in rows]
            )

    def counts(self) -> dict[str, int]:
        return table_counts(self._con, TABLES)
