# Step 1 · Email in: where the mail listener gets new messages from, behind one interface.
# Input -> output: a folder of .eml files, an .mbox replayed by date, the Gmail account, an IMAP
#   mailbox -> raw RFC 822 messages, one batch per poll.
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
- `ImapSource`: one IMAP folder with a password (Gmail / Workspace: an app password), read-only:
  EXAMINE, `BODY.PEEK[]`, never a write command; new messages by UID, kept in a state file.

`RawMail.ref` names the message inside its source (a file name, an mbox position); it goes to
logs only as a hash (`ref_hash`), since a file name can carry a subject.
"""

import contextlib
import hashlib
import imaplib
import json
import re
import ssl
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Protocol

from steps.s01_email_in.gmail import GmailApiError, GmailClient
from steps.s01_email_in.mailbox import iter_mbox
from steps.shared.stores.atomic import replace_file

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
    """The mailbox read over IMAP with a password (for Gmail / Workspace: an app password of an
    account with 2-Step Verification). The password is passed to `ImapSource` separately, so it is
    never part of a config's repr."""

    user: str
    host: str = "imap.gmail.com"
    port: int = 993
    folder: str = "INBOX"
    max_per_poll: int = 200
    timeout_s: float = 60.0


# IMAP date months are English whatever the locale (RFC 3501 date-text)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_UID = re.compile(rb"UID (\d+)")
# the only commands the source sends; a write command (STORE, COPY, MOVE, EXPUNGE, APPEND,
# SELECT, DELETE, ...) is refused before it reaches the server
_READ_ONLY_UID_COMMANDS = frozenset({"SEARCH", "FETCH"})


def imap_date(day: date) -> str:
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def _imap_ssl_verified(host: str, port: int, timeout: float | None = None) -> imaplib.IMAP4_SSL:
    # imaplib's default context does not check the server's certificate or host name
    # (ssl._create_stdlib_context): pass a verifying one, so the app password only goes to the
    # real server.
    return imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=timeout)


class ImapSource:
    """New messages of one IMAP folder, read-only.

    The folder is opened with EXAMINE (`select(readonly=True)`), never SELECT; messages are
    fetched with `BODY.PEEK[]`, which never sets \\Seen; no STORE, COPY, MOVE or EXPUNGE is ever
    sent. First poll: the messages received on or after `since` (UID SEARCH SINCE). Later polls,
    also after a restart: the UIDs above the last one offered, kept with the folder's UIDVALIDITY
    in `state_path`. When UIDVALIDITY changes (the server renumbered the folder), the poll searches
    from the day of the last poll again; the listener's store makes a message offered twice a
    no-op. `since` given explicitly (the CLI's --since) forces a backfill from that day. At most
    `max_per_poll` messages per poll; the rest come with the next one. The connection stays open
    between polls and is opened again once when the server dropped it."""

    kind = "imap"

    def __init__(
        self,
        cfg: ImapConfig,
        password: str,
        *,
        since: date,
        state_path: Path | None = None,
        force_since: bool = False,
        connect: Callable[..., Any] | None = None,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.cfg = cfg
        self._password = password
        self.since = since
        self.state_path = state_path
        self._connect_fn = connect or _imap_ssl_verified
        self._today = today
        self._conn: Any = None
        state = {} if force_since else self._load_state()
        self.uidvalidity: str | None = state.get("uidvalidity")
        self.last_uid: int | None = state.get("last_uid")
        self.last_day: date | None = (
            date.fromisoformat(state["last_day"]) if state.get("last_day") else None
        )

    def __repr__(self) -> str:  # never the password
        return f"ImapSource(folder={self.cfg.folder!r}, last_uid={self.last_uid})"

    @property
    def exhausted(self) -> bool:
        return False

    # ---- state -----------------------------------------------------------------------------------
    def _state_key(self) -> str:
        who = f"{self.cfg.host}|{self.cfg.user}|{self.cfg.folder}".lower()
        return hashlib.sha256(who.encode("utf-8")).hexdigest()[:16]

    def _load_state(self) -> dict[str, Any]:
        if self.state_path is None or not self.state_path.is_file():
            return {}
        try:
            state = json.loads(self.state_path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        # another mailbox or folder (the settings changed): start again from `since`
        return state if state.get("mailbox") == self._state_key() else {}

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        state = {
            "mailbox": self._state_key(),
            "uidvalidity": self.uidvalidity,
            "last_uid": self.last_uid,
            "last_day": self.last_day.isoformat() if self.last_day else None,
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), "utf-8")
        replace_file(tmp, self.state_path)

    # ---- the connection --------------------------------------------------------------------------
    def _open(self) -> Any:
        try:
            conn = self._connect_fn(self.cfg.host, self.cfg.port, timeout=self.cfg.timeout_s)
        except (OSError, imaplib.IMAP4.error):
            raise SourceError("imap: imap_connect_failed") from None
        try:
            conn.login(self.cfg.user, self._password)
        except imaplib.IMAP4.error:
            # the server's text may echo the account: only the reason code leaves here
            _close(conn)
            raise SourceError("imap: imap_auth_failed") from None
        except OSError:
            _close(conn)
            raise SourceError("imap: imap_connect_failed") from None
        return conn

    def _examine(self, conn: Any) -> str:
        """EXAMINE the folder (read-only) and return its UIDVALIDITY."""
        folder = self.cfg.folder
        quoted = f'"{folder}"' if " " in folder and not folder.startswith('"') else folder
        typ, _ = conn.select(quoted, readonly=True)  # imaplib sends EXAMINE for readonly=True
        if typ != "OK":
            raise SourceError("imap: imap_folder_not_found")
        _, values = conn.response("UIDVALIDITY")
        value = values[0] if values and values[0] is not None else b""
        return value.decode() if isinstance(value, bytes) else str(value)

    def _uid(self, conn: Any, command: str, *args: str) -> list[Any]:
        if command not in _READ_ONLY_UID_COMMANDS:  # belt and braces: only reads leave here
            raise SourceError("imap: imap_command_refused")
        typ, data = conn.uid(command, *args)
        if typ != "OK":
            raise SourceError(f"imap: imap_{command.lower()}_failed")
        return list(data or [])

    # ---- one poll --------------------------------------------------------------------------------
    def _new_uids(self, conn: Any, uidvalidity: str) -> list[int]:
        if self.last_uid is not None and uidvalidity == self.uidvalidity:
            data = self._uid(conn, "SEARCH", "UID", f"{self.last_uid + 1}:*")
            floor = self.last_uid
        else:
            # first poll, or the folder was renumbered: by day; the store skips what it has
            day = self.since
            if self.uidvalidity is not None and self.last_day is not None:
                day = min(self.since, self.last_day - timedelta(days=1))
            data = self._uid(conn, "SEARCH", "SINCE", imap_date(day))
            floor = 0
        uids = sorted({int(u) for chunk in data if chunk for u in chunk.split()})
        # `n:*` always answers the highest UID, even when it is below n
        return [u for u in uids if u > floor]

    def _fetch(self, conn: Any, uids: list[int]) -> list[RawMail]:
        if not uids:
            return []
        data = self._uid(conn, "FETCH", ",".join(str(u) for u in uids), "(BODY.PEEK[])")
        out: list[RawMail] = []
        for item in data:
            if not isinstance(item, tuple) or len(item) < 2:
                continue  # the closing b")" of each message
            head, raw = item[0], item[1]
            match = _UID.search(head) if isinstance(head, bytes) else None
            if match is None or not isinstance(raw, bytes):
                continue
            out.append(RawMail(raw, f"imap:{match.group(1).decode()}"))
        return out

    def _poll_once(self) -> list[RawMail]:
        if self._conn is None:
            self._conn = self._open()
        conn = self._conn
        uidvalidity = self._examine(conn)
        uids = self._new_uids(conn, uidvalidity)[: self.cfg.max_per_poll]
        mails = self._fetch(conn, uids)
        self.uidvalidity = uidvalidity
        if uids:
            self.last_uid = max(uids)
        # nothing since `since` yet: the next poll searches by day again (never from UID 1, which
        # would offer the whole folder)
        self.last_day = self._today()
        self._save_state()
        return mails

    def poll(self) -> list[RawMail]:
        try:
            try:
                mails = self._poll_once()
            except (imaplib.IMAP4.abort, OSError):
                # the server dropped an idle connection: open it again, once
                self.close()
                mails = self._poll_once()
        except (imaplib.IMAP4.abort, OSError):
            self.close()
            raise SourceError("imap: imap_connection_lost") from None
        except imaplib.IMAP4.error:
            self.close()
            raise SourceError("imap: imap_protocol_error") from None
        return send_order(mails)

    def close(self) -> None:
        if self._conn is not None:
            _close(self._conn)
            self._conn = None


def _close(conn: Any) -> None:
    """Log out without closing the folder: CLOSE would expunge on a SELECTed folder. A
    connection already gone has nothing to release."""
    with contextlib.suppress(OSError, imaplib.IMAP4.error):
        conn.logout()
