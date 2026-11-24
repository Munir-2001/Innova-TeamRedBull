# Step 2 · Delay event: the second reading with the thread's context (issue #57), for emails
#   whose first reading cannot be linked.
# Input -> output: first-pass lines + stored readings of earlier thread messages + the thread's
#   first message -> the trigger, the v3ctx prompt, the second reading without unsupported dates.
# Called by: s02_delay_event/extract.py (`extract.thread_context`).
"""The thread-context pass (issue #57, design of 24 Nov), pure functions.

The first reading stays as it is (the email, its own PDFs, two earlier messages). Only when it
lacks what linking needs, or linking fails, the email is read a second time with a longer
context (`second_pass_reason`):
- `no_lines`: the email changes a delivery (or gives a new date) but has no line;
- `no_order_or_item`: a line has neither an order number nor an item;
- `link_failed`: with a package, a line has no high / medium link.
An email that does not touch a delivery is never read again.

The long context (`ctx_user_prompt`) is the STORED readings of the earlier messages of the thread
(order numbers, items, dates; never their text) plus the thread's first message (usually
Innova's PO or chase) with the quoted copies stripped (`llm_v3.cut`). Earlier PDFs are not sent
again; the email's own PDFs are (v3pdfctx).

Safety rule, in code and not only in the prompt (`drop_unsupported_dates`): a new date
(`new_date`, `date_now`, `date_later`, `proposed_date`) of the second reading must be written in
this email or in its own PDF (a `clean.CONFIRMED` status); any other is dropped before the
cleaning. The context may help find the order and the item, never the date. `old_date` (what was
agreed before) may come from the context.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from steps.s02_delay_event.clean import CONFIRMED, clean_date, date_status
from steps.s02_delay_event.llm_v3 import (
    ALL_PDF_CHARS,
    BODY_CHARS,
    PDF_CHARS,
    Attachment,
    V3Line,
    V3Reading,
    _shares,
    cut,
)

PROMPT_VERSION_CTX, PROMPT_VERSION_PDF_CTX = "v3ctx", "v3pdfctx"
FIRST_CHARS = 1500  # the thread's first message, quoted copies stripped
MAX_EARLIER = 10  # stored readings of earlier messages, most recent first
MAX_EARLIER_LINES = 10  # lines per earlier reading
USABLE_CONFIDENCE = frozenset({"high", "medium"})
NEW_DATE_FIELDS = ("new_date", "date_now", "date_later")

THREAD_RULES = """

THREAD CONTEXT: before "--- Email to read ---" you may get the thread's first message (often
Innova's purchase order or reminder) and facts read earlier from other messages of the same
thread ("order numbers", "item", "old_date", "new_date"). They are context only: use them to
find WHICH order number and item this email is about when the email itself does not say. Never
take a date from the context as new_date, date_now, date_later or proposed_date: a new date must
be written in the email to read or in its own attachments. A date from the context can only be
old_date."""


@dataclass(frozen=True)
class EarlierLine:
    order_number: str | None
    item: str | None
    old_date: date | None
    new_date: date | None


@dataclass(frozen=True)
class EarlierReading:
    """The stored facts of one earlier thread message (no text of it)."""

    sent_date: date | None
    order_numbers: tuple[str, ...]
    lines: tuple[EarlierLine, ...]


def ctx_system_prompt(first_pass_system: str) -> str:
    """The first pass's system prompt (v3, v3pdf or silver's file) plus the thread rules."""
    return first_pass_system.rstrip() + THREAD_RULES


def ctx_prompt_version(read_pdfs: bool) -> str:
    return PROMPT_VERSION_PDF_CTX if read_pdfs else PROMPT_VERSION_CTX


def second_pass_reason(
    affects_delivery: bool | None, lines: Sequence[Mapping[str, Any]], linked: bool
) -> str | None:
    """Why the first reading needs the thread's context, or None. `lines` are the first pass's
    cleaned and linked lines (`order_n`, `item_raw`, `new_date_model`, `match_confidence`);
    `linked` = a package was there to link against (without one every line is unlinked)."""
    relevant = bool(affects_delivery) or any(ln.get("new_date_model") for ln in lines)
    if not relevant:
        return None
    if not lines:
        return "no_lines"
    if any(ln.get("order_n") is None and not ln.get("item_raw") for ln in lines):
        return "no_order_or_item"
    if linked and any(ln.get("match_confidence") not in USABLE_CONFIDENCE for ln in lines):
        return "link_failed"
    return None


def _supported(value: str | None, sent: date, text: str, pdf_text: str) -> bool:
    """The date is written in the email or its own PDFs (or is a near relative date of it)."""
    parsed, _ = clean_date(value, sent)
    if parsed is None:
        return False
    _, status = date_status(parsed, text, sent, pdf_text)
    return status in CONFIRMED


def drop_unsupported_dates(
    reading: V3Reading, sent: date, text: str, pdf_text: str
) -> tuple[V3Reading, int]:
    """The second reading with every new date that this email (`text`: subject + cut body) and
    its own PDFs (`pdf_text`) do not support set to null. Returns (reading, dates dropped)."""
    dropped = 0
    lines: list[V3Line] = []
    for line in reading.lines:
        changes: dict[str, None] = {}
        for name in NEW_DATE_FIELDS:
            value = getattr(line, name)
            if value and not _supported(value, sent, text, pdf_text):
                changes[name] = None
        dropped += len(changes)
        lines.append(line.model_copy(update=changes) if changes else line)
    update: dict[str, Any] = {"lines": lines}
    if reading.proposed_date and not _supported(reading.proposed_date, sent, text, pdf_text):
        update["proposed_date"] = None
        dropped += 1
    return reading.model_copy(update=update), dropped


def _iso(value: date | None) -> str:
    return value.isoformat() if value else "-"


def _earlier_block(earlier: Sequence[EarlierReading]) -> list[str]:
    parts = ["--- Facts read earlier from this thread (most recent first), context only ---"]
    for r in earlier[:MAX_EARLIER]:
        orders = ", ".join(r.order_numbers) if r.order_numbers else "-"
        parts.append(f"[{_iso(r.sent_date)}] order numbers: {orders}")
        for ln in r.lines[:MAX_EARLIER_LINES]:
            parts.append(
                f"  - order {ln.order_number or '-'}, item {ln.item or '-'}, "
                f"old_date {_iso(ln.old_date)}, new_date {_iso(ln.new_date)}"
            )
    return parts


def ctx_user_prompt(
    email_date: date,
    subject: str,
    body: str,
    first: tuple[date, bool, str] | None,
    earlier: Sequence[EarlierReading],
    attachments: Sequence[Attachment] = (),
) -> tuple[str, bool, bool]:
    """The second pass's user message: the thread's first message (date, sent by Innova, body;
    quoted copies stripped, cut at FIRST_CHARS), the earlier readings' facts, then the email and
    its own PDFs exactly as the first pass sends them. Returns (prompt, body cut, a PDF cut)."""
    parts = [
        f"Email date: {email_date.isoformat()} ({email_date.strftime('%A')})",
        f"Subject: {subject or ''}",
    ]
    if first is not None:
        f_date, by_innova, f_body = first
        who = "Innova" if by_innova else "other party"
        parts.append("--- First message of the thread, context only ---")
        parts.append(f"[{f_date.isoformat()}, from {who}] {cut(f_body)[:FIRST_CHARS]}")
    if earlier:
        parts.extend(_earlier_block(earlier))
    parts.append("--- Email to read ---")
    new_part = cut(body)
    parts.append(new_part[:BODY_CHARS])
    rooms = _shares([len(text) for _, _, text in attachments], ALL_PDF_CHARS, PDF_CHARS)
    for k, ((name, pages, text), room) in enumerate(zip(attachments, rooms, strict=True), 1):
        parts.append(f"--- Attachment {k}: {name}, {pages} pages ---")
        parts.append(text[:room] if room else "[omitted: too long]")
    pdf_cut = any(len(text) > room for (_, _, text), room in zip(attachments, rooms, strict=True))
    return "\n".join(parts), len(new_part) > BODY_CHARS, pdf_cut
