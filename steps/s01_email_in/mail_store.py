# Step 1 · Email in: the mail store: every message we received, once, without addresses.
# Input -> output: parsed messages (MailMessage) of a run -> mail.duckdb tables messages,
#   message_ids, message_text, attachment_text; reads for the store-backed events reader.
# Called by: s03_po_line/store_inputs.py, innova_agent/originals_cli.py (`stores info`),
#   innova_agent/nightly/readings_import.py, s02_delay_event/extract.py (readings: v2).
"""The mail store (audit 5 §3 `mail`, plan S8), insert-only, versioned by numbered migrations.

- `messages`: one row per email: `email_id` (our key, the one in the event key), the normalised
  Message-ID, `thread_id`, the parent's Message-ID (`in_reply_to`), `sender_key` and
  `sender_domain` (never the address; no To/Cc), `sent_at` in UTC, `sent_date` in Europe/Rome
  (null when the email has no usable date), `first_seen_run`, and `seq`, the order the rows
  came in (the first copy of a Message-ID is the one a reply resolves to).
- `message_ids`: (email_id, source, source_id) for mail imported with another system's id, so
  the export's numeric `email_id` stays the key (audit 5: 1,711 parsed rows share a Message-ID,
  the map is fixed once and never changes).
- `message_text`: subject and body. `attachment_text`: per PDF its number, origin (own |
  forwarded), status and cleaned text; no file name.

Ids: new mail gets `email_id = "m-" + sha256(Message-ID)[:32]`, stable across runs and without
'@'. A thread id holding an address-like part ('@' or '<') is stored the same way ("t-" + hash);
a thread is only a group, so the hash keeps it. First copy wins: a message whose `email_id` is
already stored, or (for new mail) a copy of a stored message (same Message-ID, send time and
sender), is ignored, never updated.

Shared Message-IDs (26 Nov): supplier systems reuse one Message-ID for different messages (83
ids on 1,792 live messages). New mail whose Message-ID is stored but whose send time or sender
differs is another message: it gets `variant_email_id` (a hash of Message-ID + send time +
sender + body hash) and is stored. The first copy keeps `email_id_for(Message-ID)`, so no id
already in a store changes. A reply to a shared id resolves with `parent_of`.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from steps.s01_email_in.mailbox import MailMessage
from steps.shared.stores.core import (
    MigrationError,
    load_migrations,
    open_read_only,
    open_store,
    store_version,
    table_counts,
)
from steps.shared.workdays import ROME

NAME = "mail"
MIGRATIONS = Path(__file__).parent / "migrations" / "mail"
TABLES = ["messages", "message_ids", "message_text", "attachment_text"]

Row = dict[str, Any]


def normal_message_id(value: str | None) -> str:
    return (value or "").strip().strip("<>").strip()


def _hashed(prefix: str, value: str) -> str:
    return prefix + hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def email_id_for(message_id: str) -> str:
    """The `email_id` of new mail: a stable hash of its Message-ID, no '@' in it."""
    return _hashed("m-", normal_message_id(message_id))


def variant_email_id(msg: MailMessage) -> str:
    """The `email_id` of a message whose Message-ID is already held by another message: a hash
    of the Message-ID, the send time (UTC), the sender and the body, stable across runs."""
    sent = utc_naive(msg.sent_at).isoformat() if msg.sent_at else ""
    body = hashlib.sha256((msg.body or "").encode("utf-8")).hexdigest()
    parts = (normal_message_id(msg.message_id), sent, msg.sender_key or "", body)
    return _hashed("m-", "\x00".join(parts))


# reply / forward prefixes of a subject ("RE: ", "R: ", "Fwd: ", "AW: ", "I: ", "RE[2]: ", ...)
_SUBJECT_PREFIX = re.compile(
    r"^\s*(?:(?:re|r|aw|sv|i|fw|fwd|tr|wg|rif|risposta|inoltro)\s*(?:\[\d+\])?\s*:\s*)+", re.I
)


def normal_subject(subject: str | None) -> str:
    """A subject without its reply / forward prefixes, spaces collapsed, upper case."""
    return re.sub(r"\s+", " ", _SUBJECT_PREFIX.sub("", subject or "")).strip().upper()


def parent_of(copies: Sequence["StoredEmail"], sent_at: datetime, subject: str | None) -> str:
    """For a reply sent at `sent_at` whose parent's Message-ID is shared by several stored
    messages (`copies`): the latest copy sent before the reply, preferring one with the reply's
    normalised subject; '' when none is before it (the caller keeps the first copy)."""
    before = [c for c in copies if c.sent_at < sent_at]
    same = [c for c in before if normal_subject(c.subject) == normal_subject(subject)]
    pick = max(same or before, key=lambda c: c.sent_at, default=None)
    return pick.email_id if pick else ""


def thread_key(thread_id: str) -> str:
    """A thread id as stored: kept when it is a plain token (a Gmail thread number), hashed
    when it is a Message-ID."""
    text = (thread_id or "").strip()
    if "@" in text or "<" in text:
        return _hashed("t-", normal_message_id(text))
    return text


def utc_naive(sent_at: datetime) -> datetime:
    return sent_at.astimezone(UTC).replace(tzinfo=None)


def rome_date(sent_at: datetime) -> date:
    return sent_at.astimezone(ROME).date()


@dataclass(frozen=True)
class StoredEmail:
    """One dated message as the events reader needs it (`sent_at` zoned Europe/Rome)."""

    email_id: str
    message_id: str
    thread_id: str
    in_reply_to: str
    sender_key: str
    sender_domain: str
    sent_at: datetime
    subject: str
    body: str


class MailStore:
    def __init__(self, path: Path) -> None:
        self._con = open_store(path, NAME, MIGRATIONS)

    @classmethod
    def read_only(cls, path: Path) -> "MailStore":
        """A reader's store: never created or migrated; refused when its schema is behind."""
        con = open_read_only(path)
        latest = len(load_migrations(MIGRATIONS))
        if store_version(con, NAME) != latest:
            con.close()
            raise MigrationError(f"mail store is not at schema version {latest}: {path}")
        store = cls.__new__(cls)
        store._con = con
        return store

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "MailStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---- writes ----------------------------------------------------------------------------------
    def add(
        self,
        msg: MailMessage,
        run_id: str,
        *,
        email_id: str | None = None,
        source: str | None = None,
        source_id: str | None = None,
    ) -> str | None:
        """Store one message and its text; return its `email_id`, or None when a copy is
        already stored. `email_id`, `source` and `source_id` together keep another system's
        id (import); without them the id is `email_id_for(Message-ID)`, or `variant_email_id`
        when another message already holds that Message-ID."""
        mid = normal_message_id(msg.message_id)
        if email_id is None:
            if source is not None or source_id is not None:
                raise ValueError("source and source_id come with an explicit email_id")
            if self.stored_id(msg) is not None:
                return None
            email_id = email_id_for(mid)
            if self._exists("SELECT 1 FROM messages WHERE message_id = ? LIMIT 1", [mid]):
                email_id = variant_email_id(msg)  # a shared Message-ID: another message
        else:
            if not (email_id.strip() and source and source_id):
                raise ValueError("an explicit email_id needs its source and source_id")
            if "@" in email_id:
                raise ValueError("an email_id must not hold '@'")
            mapped = "SELECT 1 FROM message_ids WHERE source = ? AND source_id = ? LIMIT 1"
            if self._exists(mapped, [source, source_id]):
                return None
        if self._exists("SELECT 1 FROM messages WHERE email_id = ? LIMIT 1", [email_id]):
            return None
        sent_at = msg.sent_at
        self._con.begin()
        try:
            row = self._con.execute("SELECT coalesce(max(seq), 0) + 1 FROM messages").fetchone()
            seq = int(row[0]) if row else 1
            self._con.execute(
                "INSERT INTO messages (email_id, seq, message_id, thread_id, in_reply_to, "
                "sender_key, sender_domain, sent_at, sent_date, first_seen_run) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    email_id,
                    seq,
                    mid,
                    thread_key(msg.thread_id) or email_id,
                    normal_message_id(msg.in_reply_to),
                    msg.sender_key,
                    msg.sender_domain,
                    utc_naive(sent_at) if sent_at else None,
                    rome_date(sent_at) if sent_at else None,
                    run_id,
                ],
            )
            self._con.execute(
                "INSERT INTO message_text VALUES (?, ?, ?)", [email_id, msg.subject, msg.body]
            )
            if msg.attachments:
                self._con.executemany(
                    "INSERT INTO attachment_text VALUES (?, ?, ?, ?, ?)",
                    [
                        [email_id, n, pdf.origin, pdf.status, pdf.text]
                        for n, pdf in enumerate(msg.attachments, 1)
                    ],
                )
            if source is not None:
                self._con.execute(
                    "INSERT INTO message_ids VALUES (?, ?, ?)", [email_id, source, source_id]
                )
        except BaseException:
            self._con.rollback()
            raise
        self._con.commit()
        return email_id

    # ---- reads -----------------------------------------------------------------------------------
    def stored_id(self, msg: MailMessage) -> str | None:
        """The `email_id` of the stored copy of `msg` (same Message-ID, send time and sender;
        the first one in store order), or None."""
        sent = utc_naive(msg.sent_at) if msg.sent_at else None
        row = self._con.execute(
            "SELECT email_id FROM messages WHERE message_id = ? "
            "AND sent_at IS NOT DISTINCT FROM ? AND coalesce(sender_key, '') = ? "
            "ORDER BY seq LIMIT 1",
            [normal_message_id(msg.message_id), sent, msg.sender_key or ""],
        ).fetchone()
        return str(row[0]) if row else None

    def dated_until(self, as_of: date) -> list[StoredEmail]:
        """Every message sent on or before `as_of` (Rome date), in send order."""
        rows = self._con.execute(
            "SELECT m.email_id, m.message_id, m.thread_id, m.in_reply_to, m.sender_key, "
            "m.sender_domain, m.sent_at, t.subject, t.body "
            "FROM messages m LEFT JOIN message_text t USING (email_id) "
            "WHERE m.sent_date <= ? ORDER BY m.sent_at, m.email_id",
            [as_of],
        ).fetchall()
        return [
            StoredEmail(
                email_id=r[0],
                message_id=r[1],
                thread_id=r[2],
                in_reply_to=r[3] or "",
                sender_key=r[4] or "",
                sender_domain=r[5] or "",
                sent_at=r[6].replace(tzinfo=UTC).astimezone(ROME),
                subject=r[7] or "",
                body=r[8] or "",
            )
            for r in rows
        ]

    def undated(self) -> int:
        """Messages without a usable send date: they cannot be placed in send order."""
        row = self._con.execute("SELECT count(*) FROM messages WHERE sent_date IS NULL").fetchone()
        return int(row[0]) if row else 0

    def ids_by_message_id_and_time(self) -> dict[tuple[str, datetime | None], str]:
        """(Message-ID, send time as stored) -> the `email_id` of its first stored copy, over
        all stored mail: a shared Message-ID maps each of its messages apart."""
        rows = self._con.execute(
            "SELECT message_id, sent_at, arg_min(email_id, seq) FROM messages "
            "WHERE message_id <> '' GROUP BY message_id, sent_at"
        ).fetchall()
        return {(r[0], r[1]): r[2] for r in rows}

    def first_by_message_id(self, as_of: date) -> dict[str, str]:
        """Message-ID -> the `email_id` of its first stored copy, over the mail of `as_of`."""
        rows = self._con.execute(
            "SELECT message_id, arg_min(email_id, seq) FROM messages "
            "WHERE sent_date <= ? AND message_id <> '' GROUP BY message_id",
            [as_of],
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def email_ids(self) -> dict[str, str]:
        """Message-ID -> the `email_id` of its first stored copy, over all stored mail."""
        rows = self._con.execute(
            "SELECT message_id, arg_min(email_id, seq) FROM messages "
            "WHERE message_id <> '' GROUP BY message_id"
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def message_ids_by_email_id(self) -> dict[str, str]:
        """`email_id` -> its normalised Message-ID ('' when it has none), over all stored mail."""
        rows = self._con.execute("SELECT email_id, message_id FROM messages").fetchall()
        return {r[0]: r[1] for r in rows}

    def sent_at_by_email_id(self) -> dict[str, datetime | None]:
        """`email_id` -> its send time as stored (UTC, naive; None when undated)."""
        rows = self._con.execute("SELECT email_id, sent_at FROM messages").fetchall()
        return {r[0]: r[1] for r in rows}

    def source_ids(self, source: str) -> dict[str, str]:
        """Another system's id -> our `email_id`, for the mail imported from `source`."""
        rows = self._con.execute(
            "SELECT source_id, email_id FROM message_ids WHERE source = ?", [source]
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def own_pdf_texts(self, as_of: date) -> dict[str, str]:
        """Per email of `as_of`, the text of its OWN PDFs joined as `attachments.own_pdf_text`
        does; a forwarded PDF never counts."""
        rows = self._con.execute(
            "SELECT a.email_id, string_agg(coalesce(a.text, ''), chr(10) ORDER BY a.n) "
            "FROM attachment_text a JOIN messages m USING (email_id) "
            "WHERE a.origin = 'own' AND m.sent_date <= ? GROUP BY a.email_id",
            [as_of],
        ).fetchall()
        return {r[0]: r[1] or "" for r in rows}

    def counts(self) -> dict[str, int]:
        return table_counts(self._con, TABLES)

    def _exists(self, sql: str, params: Sequence[Any]) -> bool:
        return self._con.execute(sql, list(params)).fetchone() is not None
