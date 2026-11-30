# Step 1 · Email in: the mail listener's own store: one row per processed arrival, every attempt,
#   the dead letters, the delay events it built, and the read model the API picks up.
# Input -> output: the listener's outcomes -> listener.duckdb (insert-only) and published/*.parquet
#   + published/VERSION (atomic file replace).
# Called by: innova_agent/listener/service.py; innova_agent/listener/overlay.py reads published/.
"""The listener store (`<LISTENER_ROOT>/listener.duckdb`), insert-only, numbered migrations.

- `arrivals`: one row per message the listener finished (`arrival_key`, see `arrival_key`), with
  our `email_id`, the source kind, a hash of its place in the source, the listener's clock
  (`received_at`, UTC), send time and Rome day, thread, sender key (a domain or code, never the
  address), the triage kind and rule, the final kind (after an LLM reading of an unsure email),
  the paths run and the counts. No subject, body or address.
- `attempts`: every try (ok / failed with an error class name, never a message).
- `dead_letters`: a message that failed `max_attempts` times; its raw bytes go to
  `<root>/dead/<arrival_key>.eml` for a person to look at and drop again.
- `events`: the Part A `delay_events` rows the listener built, `event_no` in insert order (the
  API's stable event id), unique by `event_key`.
- `agent_runs`: the audit rows of the agents the listener ran (names, counts, hashes).

**Published read model.** The API never opens this DuckDB file (a writer holds its lock). After
each change the listener writes `published/delay_events.parquet` (Part A columns + `event_no` +
`message_key`, a hash of the email's Message-ID),
`published/arrivals.parquet` and last `published/VERSION`, each by an atomic `os.replace`
(retried while a reader holds the file on Windows, `stores/atomic.py`); the API reloads when
VERSION changes.
"""

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from steps.s01_email_in.mail_store import normal_message_id, utc_naive
from steps.s01_email_in.mailbox import MailMessage
from steps.shared.contract import schema as cs
from steps.shared.stores.atomic import replace_file
from steps.shared.stores.core import open_store, table_counts

NAME = "listener"
FILE = "listener.duckdb"
MIGRATIONS = Path(__file__).parent / "migrations" / "listener"
TABLES = ["arrivals", "attempts", "dead_letters", "events", "agent_runs"]
PUBLISHED = "published"
VERSION_FILE = "VERSION"
EVENTS_FILE = "delay_events.parquet"
ARRIVALS_FILE = "arrivals.parquet"
HIGHLIGHTED = ("delay", "confirmation")
# published beside the Part A columns: the email's `mail_store.email_id_for(Message-ID)`, the key
# the package's `email_ids` table (contract B17) maps its own email ids to
MESSAGE_KEY = "message_key"

Row = dict[str, Any]

ARRIVALS_SCHEMA = pa.schema(
    [
        ("email_id", pa.string()),
        ("kind", pa.string()),
        ("triage_rule", pa.string()),
        ("received_at", pa.timestamp("us")),
        ("sent_date", pa.date32()),
        ("n_events", pa.int32()),
        ("n_documents", pa.int32()),
    ]
)


def arrival_key(msg: MailMessage) -> str:
    """The listener's idempotency key: Message-ID + send time (UTC) + sender key + body hash,
    the parts of the mail store's variant id. The same message offered twice (a folder re-poll,
    a replay, a push and a poll) has one key; a supplier system that reuses one Message-ID for
    another message does not."""
    sent = utc_naive(msg.sent_at).isoformat() if msg.sent_at else ""
    body = hashlib.sha256((msg.body or "").encode("utf-8")).hexdigest()
    parts = (normal_message_id(msg.message_id), sent, msg.sender_key or "", body)
    return "a-" + hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:32]


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(type(value).__name__)


class ListenerStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._con = open_store(root / FILE, NAME, MIGRATIONS)

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "ListenerStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---- reads -----------------------------------------------------------------------------------
    def done(self, key: str) -> bool:
        return self._one("SELECT 1 FROM arrivals WHERE arrival_key = ?", [key]) is not None

    def dead(self, key: str) -> bool:
        return self._one("SELECT 1 FROM dead_letters WHERE arrival_key = ?", [key]) is not None

    def attempts(self, key: str) -> int:
        row = self._one("SELECT count(*) FROM attempts WHERE arrival_key = ?", [key])
        return int(row[0]) if row else 0

    def thread_highlighted(self, thread_id: str, before: datetime | None) -> bool:
        """An earlier message of the thread (sent before `before`) was highlighted."""
        row = self._one(
            "SELECT 1 FROM arrivals WHERE thread_id = ? AND kind IN ('delay', 'confirmation') "
            "AND (? IS NULL OR sent_at < ?) LIMIT 1",
            [thread_id, before, before],
        )
        return row is not None

    def known_sender(self, sender_key: str, before: datetime | None) -> bool:
        """The sender wrote highlighted mail before `before`."""
        if not sender_key:
            return False
        row = self._one(
            "SELECT 1 FROM arrivals WHERE sender_key = ? AND kind IN ('delay', 'confirmation') "
            "AND (? IS NULL OR sent_at < ?) LIMIT 1",
            [sender_key, before, before],
        )
        return row is not None

    def has_event(self, event_key: str) -> bool:
        return self._one("SELECT 1 FROM events WHERE event_key = ?", [event_key]) is not None

    def dead_letters(self) -> list[Row]:
        rows = self._con.execute(
            "SELECT arrival_key, dead_at, attempts, last_error FROM dead_letters ORDER BY dead_at"
        ).fetchall()
        names = ("arrival_key", "dead_at", "attempts", "last_error")
        return [dict(zip(names, r, strict=True)) for r in rows]

    def kind_counts(self) -> dict[str, int]:
        rows = self._con.execute("SELECT kind, count(*) FROM arrivals GROUP BY kind").fetchall()
        return {str(k): int(n) for k, n in rows}

    def rule_counts(self) -> dict[str, int]:
        rows = self._con.execute(
            "SELECT triage_kind || ':' || triage_rule, count(*) FROM arrivals GROUP BY 1"
        ).fetchall()
        return {str(k): int(n) for k, n in rows}

    def counts(self) -> dict[str, int]:
        return table_counts(self._con, TABLES)

    # ---- writes ----------------------------------------------------------------------------------
    def add_attempt(
        self, key: str, attempt: int, status: str, error: str | None, seconds: float
    ) -> None:
        self._con.execute(
            "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?)",
            [key, attempt, _now(), status, error, seconds],
        )

    def add_arrival(self, row: Row) -> None:
        columns = [
            "arrival_key", "email_id", "source", "ref_hash", "received_at", "sent_at",
            "sent_date", "thread_id", "sender_key", "triage_kind", "triage_rule", "kind",
            "paths", "n_events", "n_documents", "counts_json", "run_id",
        ]  # fmt: skip
        marks = ", ".join("?" for _ in columns)
        self._con.execute(
            f"INSERT INTO arrivals ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
            [row.get(c) for c in columns],
        )

    def add_dead_letter(self, key: str, attempts: int, error: str | None, raw: bytes) -> Path:
        folder = self.root / "dead"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.eml"
        if not path.exists():
            path.write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        self._con.execute(
            "INSERT INTO dead_letters VALUES (?, ?, ?, ?, ?, ?)",
            [key, _now(), attempts, error, sha, path.name],
        )
        return path

    def add_events(self, key: str, rows: Sequence[Row], event_keys: Sequence[str]) -> int:
        """Insert the rows whose event key is new; return how many were inserted."""
        added = 0
        self._con.begin()
        try:
            for row, event_key in zip(rows, event_keys, strict=True):
                if self.has_event(event_key):
                    continue
                last = self._one("SELECT coalesce(max(event_no), 0) FROM events", [])
                self._con.execute(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        int(last[0] if last else 0) + 1,
                        key,
                        row["email_id"],
                        event_key,
                        json.dumps(row, default=_jsonable, sort_keys=True),
                        _now(),
                    ],
                )
                added += 1
        except BaseException:
            self._con.rollback()
            raise
        self._con.commit()
        return added

    def add_agent_run(self, key: str, agent: str, entity_id: str, details: Row) -> None:
        self._con.execute(
            "INSERT INTO agent_runs VALUES (?, ?, ?, ?, ?)",
            [key, _now(), agent, entity_id, json.dumps(details, default=_jsonable, sort_keys=True)],
        )

    # ---- the published read model ---------------------------------------------------------------
    def publish(self) -> str:
        """Write the API's read model (see the module doc); return the new version."""
        out = self.root / PUBLISHED
        out.mkdir(parents=True, exist_ok=True)
        _write_parquet(out / EVENTS_FILE, self._events_table())
        _write_parquet(out / ARRIVALS_FILE, self._arrivals_table())
        row = self._one(
            "SELECT (SELECT count(*) FROM arrivals), (SELECT count(*) FROM events), "
            "(SELECT coalesce(max(received_at), TIMESTAMP '1970-01-01') FROM arrivals)",
            [],
        )
        version = f"{row[0]}-{row[1]}-{row[2].isoformat()}" if row else "0"
        tmp = out / (VERSION_FILE + ".tmp")
        tmp.write_text(version, encoding="utf-8")
        replace_file(tmp, out / VERSION_FILE)
        return version

    def _events_table(self) -> pa.Table:
        rows = self._con.execute(
            "SELECT event_no, row_json FROM events ORDER BY event_no"
        ).fetchall()
        schema = cs.DELAY_EVENTS.schema.append(pa.field("event_no", pa.int64())).append(
            pa.field(MESSAGE_KEY, pa.string())
        )
        records = []
        for event_no, raw in rows:
            row = json.loads(raw)
            for name in schema.names:
                kind = schema.field(name).type
                if pa.types.is_date(kind) and isinstance(row.get(name), str):
                    row[name] = date.fromisoformat(row[name])
            records.append(
                {
                    **{n: row.get(n) for n in cs.DELAY_EVENTS.schema.names},
                    "event_no": event_no,
                    MESSAGE_KEY: row.get(MESSAGE_KEY),
                }
            )
        return pa.Table.from_pylist(records, schema=schema)

    def _arrivals_table(self) -> pa.Table:
        rows = self._con.execute(
            "SELECT email_id, kind, triage_rule, received_at, sent_date, n_events, n_documents "
            "FROM arrivals WHERE kind IN ('delay', 'confirmation') ORDER BY received_at"
        ).fetchall()
        return pa.Table.from_pylist(
            [dict(zip(ARRIVALS_SCHEMA.names, r, strict=True)) for r in rows], schema=ARRIVALS_SCHEMA
        )

    def _one(self, sql: str, params: list[Any]) -> tuple[Any, ...] | None:
        return self._con.execute(sql, params).fetchone()


def _write_parquet(path: Path, table: pa.Table) -> None:
    tmp = path.with_name(path.name + ".tmp")
    pq.write_table(table, tmp)
    replace_file(tmp, path)


def published_version(root: Path) -> str | None:
    try:
        return (root / PUBLISHED / VERSION_FILE).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def read_published(root: Path) -> tuple[list[Row], list[Row]]:
    """(delay event rows, highlighted arrivals) of the published read model; empty when nothing
    was published yet."""
    out = root / PUBLISHED
    events = pq.read_table(out / EVENTS_FILE).to_pylist() if (out / EVENTS_FILE).is_file() else []
    arrivals = (
        pq.read_table(out / ARRIVALS_FILE).to_pylist() if (out / ARRIVALS_FILE).is_file() else []
    )
    return events, arrivals
