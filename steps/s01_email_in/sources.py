# Step 1 · Email in: where the mail listener gets new messages from, behind one interface.
# Input -> output: a folder of .eml files, an .mbox replayed by date, (later) the live mailbox ->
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
- `GmailSource`, `ImapSource`: the live mailbox, config only. `poll` raises NotImplementedError
  and makes no network call until Innova IT grants the access (mail-listener.md §5).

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


# ---- the live mailbox: config only until Innova IT grants the access -----------------------------
@dataclass(frozen=True)
class GmailConfig:
    """Gmail API, read-only (mail-listener.md §5.1, the recommendation). A service account with
    domain-wide delegation to the purchasing mailbox only, scope `gmail.readonly`; push through
    `users.watch` on a Pub/Sub topic, then `users.history.list` from the last stored history id;
    a poll every `poll_minutes` as the fallback when no push arrives."""

    mailbox: str  # the purchasing mailbox the delegation covers
    credentials_env: str = "GMAIL_SERVICE_ACCOUNT_JSON"  # path to the key file, in .env only
    scopes: tuple[str, ...] = (GMAIL_READONLY_SCOPE,)
    label: str = "INBOX"
    pubsub_topic: str | None = None  # projects/<p>/topics/<t>; None = poll only
    poll_minutes: int = 5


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
    "the live mailbox is not connected yet: Innova IT must grant read-only access "
    "(docs/reference/mail-listener.md §5)"
)


class GmailSource:
    kind = "gmail"

    def __init__(self, cfg: GmailConfig) -> None:
        self.cfg = cfg

    @property
    def exhausted(self) -> bool:
        return False

    def poll(self) -> list[RawMail]:
        # TODO(#70): users.history.list from the stored history id, users.messages.get
        # (format=raw) per new message; users.watch renewed daily for the push.
        raise NotImplementedError(NOT_CONNECTED)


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
