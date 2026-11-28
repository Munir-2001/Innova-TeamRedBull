# Step 1 · Email in: where the mail listener gets new messages from, behind one interface.
# Input -> output: a folder of .eml files, an .mbox replayed by date, the Gmail account ->
#   raw RFC 822 messages, one batch per poll.
# Called by: innova_agent/listener/service.py (`innova-agent listen`).
"""`MailSource`: the listener's mail sources (docs/reference/mail-listener.md §3).

Every source yields raw RFC 822 bytes, as the nightly's mbox / maildir readers do, so the same
`mailbox.parse_message` parses them all. A source only reads: it never moves, deletes, marks or
writes a message (the listener's store decides what was already processed).

- `FolderSource`: new `.eml` files of a folder (the demo, the tests, and an export dropped by
  hand). A file still being written (modified less than `settle_s` ago) waits for the next poll.
- `MboxReplaySource`: the messages of an existing .mbox sent on or after `since` (and before
  `until`), in send order, `batch` per poll, simulating their arrival on history. Opened 'rb'.
- `GmailSource`: the Gmail account an admin connected in Settings (OAuth, gmail.readonly only),
  through the REST calls of `gmail.py`: new messages by history id, each fetched as raw RFC 822.
- `ImapSource`: config only. `poll` raises NotImplementedError and makes no network call.

`RawMail.ref` names the message inside its source (a file name, an mbox position); it goes to
logs only as a hash (`ref_hash`), since a file name can carry a subject.
"""

import hashlib
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal, Protocol

from steps.s01_email_in.gmail import GmailApiError, GmailClient
from steps.s01_email_in.mailbox import iter_mbox

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class SourceError(RuntimeError):
    """A source cannot be read (missing folder or file). Names the kind of source only."""


@dataclass(frozen=True)
class RawMail:
    raw: bytes
    ref: str  # position inside the source; never logged as is

    @property
    def ref_hash(self) -> str:
        return hashlib.sha256(self.ref.encode("utf-8")).hexdigest()[:16]


class MailSource(Protocol):
    """One poll = the messages that arrived since the last one (possibly none)."""

    kind: str

    def poll(self) -> list[RawMail]: ...

    @property
    def exhausted(self) -> bool:
        """True when the source can never yield more (a replay at its end); a live source never
        is."""
        ...


def _sent_at(raw: bytes) -> datetime | None:
    headers = BytesHeaderParser().parsebytes(raw, headersonly=True)
    try:
        sent = parsedate_to_datetime(str(headers["date"])) if headers["date"] else None
    except (TypeError, ValueError):
        return None
    if sent is not None and sent.tzinfo is None:
        sent = sent.replace(tzinfo=UTC)
    return sent


def send_order(mails: list[RawMail]) -> list[RawMail]:
    """A batch in send order (undated last, then by ref): a reply never goes before its parent
    within one batch."""

    def key(m: RawMail) -> tuple[bool, float, str]:
        sent = _sent_at(m.raw)
        return (sent is None, sent.timestamp() if sent else 0.0, m.ref)

    return sorted(mails, key=key)


class FolderSource:
    """New `.eml` files in `path` (not recursive). A file is offered once per (name, size,
    mtime); the listener's store makes a second offer of the same message a no-op anyway."""

    kind = "folder"

    def __init__(
        self, path: Path, settle_s: float = 2.0, clock: Callable[[], float] = time.time
    ) -> None:
        self.path = path
        self.settle_s = settle_s
        self._clock = clock
        self._seen: set[tuple[str, int, int]] = set()

    @property
    def exhausted(self) -> bool:
        return False

    def poll(self) -> list[RawMail]:
        if not self.path.is_dir():
            raise SourceError("inbox folder not found")
        now = self._clock()
        out: list[RawMail] = []
        for file in sorted(self.path.glob("*.eml")):
            try:
                stat = file.stat()
            except OSError:
                continue  # removed between glob and stat
            stamp = (file.name, stat.st_size, stat.st_mtime_ns)
            if stamp in self._seen or now - stat.st_mtime < self.settle_s:
                continue
            self._seen.add(stamp)
            out.append(RawMail(file.read_bytes(), file.name))
        return send_order(out)


class MboxReplaySource:
    """The messages of `path` sent on or after `since` (Rome or UTC day boundaries do not matter
    at this grain: the store keeps the exact time) and before `until`, in send order, `batch`
    per poll. Undated messages are skipped: they cannot be placed in time."""

    kind = "mbox"

    def __init__(self, path: Path, since: date, until: date | None = None, batch: int = 1) -> None:
        if batch < 1:
            raise ValueError("batch must be at least 1")
        self.path, self.since, self.until, self.batch = path, since, until, batch
        self._queue: list[RawMail] | None = None
        self.skipped_undated = 0

    def _load(self) -> list[RawMail]:
        if not self.path.is_file():
            raise SourceError("mbox file not found")
        picked: list[tuple[datetime, int, bytes]] = []
        for n, raw in enumerate(iter_mbox(self.path)):
            sent = _sent_at(raw)
            if sent is None:
                self.skipped_undated += 1
                continue
            day = sent.astimezone(UTC).date()
            if day < self.since or (self.until is not None and day >= self.until):
                continue
            picked.append((sent, n, raw))
        picked.sort(key=lambda p: (p[0], p[1]))
        return [RawMail(raw, f"mbox:{n}") for _, n, raw in picked]

    @property
    def exhausted(self) -> bool:
        return self._queue is not None and not self._queue

    def poll(self) -> list[RawMail]:
        if self._queue is None:
            self._queue = self._load()
        out, self._queue = self._queue[: self.batch], self._queue[self.batch :]
        return out

    def __iter__(self) -> Iterator[RawMail]:
        while not self.exhausted:
            yield from self.poll()


# ---- the live mailbox ------------------------------------------------------------------------
class GmailSource:
    """The connected Gmail account (Settings > Connections, OAuth, scope gmail.readonly).

    First poll: the messages received on or after `since` (when no history id is stored yet), then
    the history from the account's current history id. Later polls: the messages added since the
    last history id. When Google no longer keeps that history (`history_expired`), the poll lists
    again from `since`; the listener's store makes a message offered twice a no-op. `on_sync`
    gets the new history id after each poll (the app stores it, with the time of the sync).
    At most `max_per_poll` messages per poll; the rest come with the next one."""

    kind = "gmail"

    def __init__(
        self,
        client: GmailClient,
        *,
        since: date,
        history_id: str | None = None,
        on_sync: Callable[[str], None] | None = None,
        max_per_poll: int = 200,
    ) -> None:
        self.client = client
        self.since = since
        self.history_id = history_id
        self._on_sync = on_sync
        self.max_per_poll = max_per_poll
        self._backlog: list[str] = []

    @property
    def exhausted(self) -> bool:
        return False

    def _new_ids(self) -> list[str]:
        if self.history_id is not None:
            try:
                ids, self.history_id = self.client.added_since(self.history_id)
                return ids
            except GmailApiError as exc:
                if exc.code != "history_expired":
                    raise
        current = str(self.client.profile().get("historyId", ""))
        ids = list(reversed(self.client.message_ids_since(self.since, limit=10_000)))
        self.history_id = current or None
        return ids

    def poll(self) -> list[RawMail]:
        try:
            for message_id in self._new_ids():
                if message_id not in self._backlog:
                    self._backlog.append(message_id)
            batch, self._backlog = (
                self._backlog[: self.max_per_poll],
                self._backlog[self.max_per_poll :],
            )
            out = [RawMail(self.client.raw(i), f"gmail:{i}") for i in batch]
        except GmailApiError as exc:
            raise SourceError(f"gmail: {exc.code}") from None
        if self._on_sync is not None and self.history_id is not None:
            self._on_sync(self.history_id)
        return send_order(out)


@dataclass(frozen=True)
class ImapConfig:
    """IMAP, read-only (`EXAMINE`, never `SELECT`), with IDLE when the server offers it, else a
    poll by UID above the last stored UID (UIDVALIDITY kept beside it)."""

    host: str
    user: str
    password_env: str = "IMAP_PASSWORD"  # noqa: S105 - the name of a .env variable
    port: int = 993
    folder: str = "INBOX"
    idle: bool = True
    poll_minutes: int = 5
    auth: Literal["password", "xoauth2"] = "xoauth2"


NOT_CONNECTED = (
    "the IMAP mailbox is not connected: use the Gmail connection (Settings > Connections) "
    "or a folder source (docs/reference/mail-listener.md §5)"
)


class ImapSource:
    kind = "imap"

    def __init__(self, cfg: ImapConfig) -> None:
        self.cfg = cfg

    @property
    def exhausted(self) -> bool:
        return False

    def poll(self) -> list[RawMail]:
        # TODO(#70): EXAMINE the folder, UID SEARCH above the last stored UID, FETCH BODY.PEEK[]
        # (never sets \Seen); IDLE between polls.
        raise NotImplementedError(NOT_CONNECTED)
