# Step 1 · Email in: reads the purchasing mailbox (.mbox / maildir), read-only, and keeps the new
#   messages of the day, with the text of their PDF attachments.
# Input -> output: mailbox file or folder -> parsed messages (id, date, sender domain, text, PDFs).
# Called by: s02_delay_event/extract.py.
"""Mailbox sources for the extraction step: an .mbox file or a maildir, read-only.

Parsing follows silver's `parse_mbox.py`: the plain-text body is preferred, HTML is stripped
of tags, whitespace is collapsed per line and the text is cut at 20,000 characters. A message
without a Message-ID gets a stable id from the hash of its bytes. The PDF attachments of the
messages `read_pdfs` selects are read with `attachments.pdf_attachments`. IMAP and Microsoft Graph
(`Mail.Read`) are interfaces only: TODO once Innova IT grants the mailbox access (deploy §3).
"""

import hashlib
import html
import mailbox
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path

from steps.s01_email_in.attachments import MAX_PAGES, PdfText, pdf_attachments
from steps.s01_email_in.sender import sender_domain, sender_key
from steps.shared.nightly.config import MailboxConfig, SenderConfig

BODY_LIMIT = 20000
_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"(?is)<(script|style).*?</\1>")
_SPACES = re.compile(r"[ \t\r\f\v]+")
_MSG_ID = re.compile(r"<[^>]+>")


class MailboxError(ValueError):
    """The mailbox cannot be opened."""


@dataclass(frozen=True)
class MailMessage:
    message_id: str
    thread_id: str
    sent_at: datetime | None
    sender_domain: str  # lower case, '' if unknown; the address itself is never kept
    subject: str
    body: str
    sender_key: str = ""  # domain or anonymised code (sender.py), never the address
    in_reply_to: str = ""  # parent message id, for thread links
    attachments: tuple[PdfText, ...] = ()  # the PDF attachments, cleaned text layer
    # '' for the first message of a Message-ID in a run; another message that reuses it (a
    # supplier system's shared id) gets a tag here, so `key` tells the two apart
    variant: str = ""

    @property
    def sent_date(self) -> date | None:
        return self.sent_at.date() if self.sent_at else None

    @property
    def key(self) -> str:
        """The message's key within a run: its Message-ID, tagged for a shared one."""
        return f"{self.message_id}#{self.variant}" if self.variant else self.message_id


def _text_of(msg: EmailMessage) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        text = str(part.get_content())
        if part.get_content_type() == "text/html":
            text = html.unescape(_TAG.sub(" ", _SCRIPT.sub(" ", text)))
        return _SPACES.sub(" ", text)[:BODY_LIMIT]
    except (LookupError, ValueError, AttributeError):
        return ""


def _first_id(header: str | None) -> str:
    found = _MSG_ID.findall(header or "")
    return found[0] if found else ""


def _domain(sender: str | None) -> str:
    return sender_domain(sender)


PdfChoice = bool | Callable[[str], bool]  # all / none, or per message-id


def parse_message(
    raw: bytes,
    *,
    sender: SenderConfig | None = None,
    read_pdfs: PdfChoice = False,
    max_pages: int = MAX_PAGES,
) -> MailMessage:
    msg = message_from_bytes(raw, policy=policy.default)
    assert isinstance(msg, EmailMessage)  # noqa: S101 - policy.default always builds one
    message_id = str(msg["message-id"] or "").strip()
    if not message_id:
        message_id = "sha256:" + hashlib.sha256(raw).hexdigest()[:32]
    thread = (
        str(msg["x-gm-thrid"] or "").strip()
        or _first_id(str(msg["references"] or ""))
        or _first_id(str(msg["in-reply-to"] or ""))
        or message_id
    )
    try:
        sent_at = parsedate_to_datetime(str(msg["date"])) if msg["date"] else None
    except (TypeError, ValueError):
        sent_at = None
    if sent_at is not None and sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=UTC)  # comparable with the zoned dates
    wanted = read_pdfs(message_id) if callable(read_pdfs) else read_pdfs
    return MailMessage(
        message_id=message_id,
        thread_id=thread,
        sent_at=sent_at,
        sender_domain=_domain(str(msg["from"] or "")),
        subject=str(msg["subject"] or ""),
        body=_text_of(msg),
        sender_key=sender_key(str(msg["from"] or ""), sender or SenderConfig()),
        in_reply_to=_first_id(str(msg["in-reply-to"] or "")),
        attachments=pdf_attachments(msg, max_pages) if wanted else (),
    )


def iter_mbox(path: Path) -> Iterator[bytes]:
    """Raw messages of an mbox file, opened 'rb' (Python's `mailbox.mbox` opens it 'rb+').
    Split as silver's parse_mbox.py: a 'From ' line after a blank line starts a message."""
    buf: list[bytes] = []
    prev_blank = True
    with path.open("rb") as handle:
        for line in handle:
            if line.startswith(b"From ") and prev_blank and buf:
                yield b"".join(buf[1:])
                buf = []
            buf.append(line)
            prev_blank = line in (b"\n", b"\r\n")
    if buf:
        yield b"".join(buf[1:])


def iter_maildir(path: Path) -> Iterator[bytes]:
    box: mailbox.Maildir = mailbox.Maildir(path, factory=None, create=False)
    for key in sorted(box.iterkeys()):
        yield box.get_bytes(key)


def iter_messages(
    cfg: MailboxConfig,
    *,
    sender: SenderConfig | None = None,
    read_pdfs: PdfChoice = False,
    max_pages: int = MAX_PAGES,
) -> Iterator[MailMessage]:
    """Every message of the configured mailbox, in mailbox order (read-only)."""
    path = Path(cfg.path) if cfg.path else None
    if cfg.kind == "mbox":
        if path is None or not path.is_file():
            raise MailboxError("mbox file not found")
        raws = iter_mbox(path)
    elif cfg.kind == "maildir":
        if path is None or not path.is_dir():
            raise MailboxError("maildir folder not found")
        raws = iter_maildir(path)
    else:
        # TODO(#23): IMAP (read-only, EXAMINE) and Microsoft Graph (Mail.Read) once Innova IT
        # grants access; both must yield raw RFC 822 bytes like the file sources.
        raise MailboxError(f"mailbox kind {cfg.kind} is not implemented yet (TODO)")
    for raw in raws:
        yield parse_message(raw, sender=sender, read_pdfs=read_pdfs, max_pages=max_pages)
