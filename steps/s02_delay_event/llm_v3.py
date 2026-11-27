# Step 2 · Delay event: the extraction prompt (silver's v3 + PDF attachments) and the output schema
#   the LLM must fill.
# Input -> output: email text and PDF texts -> prompt; model JSON -> V3Reading.
# Called by: s02_delay_event/extract.py.
"""The v3 extraction prompt and schema, ported from silver's `pipeline/llm_v3.py` (prompt v3).

Same enums, JSON schema, system prompt, body cut and user-prompt layout. Differences:
- the three example PO numbers in the prompt are invented (this repo never carries real order
  numbers); `extract.system_prompt_file` lets silver run its exact text;
- prompt "v3pdf" (`extract.read_pdfs: true`, off by default until the pilot is scored): the
  email's PDF attachments (cleaned text layer, step 01) follow the body as
  "--- Attachment N: <file>, <pages> pages ---", and `ATTACHMENTS` is appended to the system
  prompt. The schema is v3's, unchanged.
- Budgets: the whole prompt must fit Ollama's `num_ctx`, which silently cuts a longer prompt.
  Body only (v3) the default is silver's 6,144 tokens: system ~4.8k chars + body 6,000 + context
  2 × 800 ≈ 12.4k chars ≈ 4.1k tokens at 3 chars a token, ~2k left for the answer. With PDFs
  (v3pdf) it is 16,384: worst case system ~4.8k chars + body 6,000 + context 2 × (800 + 2 ×
  1,500) + attachments 24,000 ≈ 42k chars ≈ 14k tokens, leaving ~2k for the answer. The
  attachments share their budget fairly (`_shares`).
The model's output is validated with `V3Reading` before anything is stored.
"""

import re
from collections.abc import Sequence
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

PROMPT_VERSION, PROMPT_VERSION_PDF = "v3", "v3pdf"
BODY_CHARS, CTX_CHARS, N_CTX = 6000, 800, 2
PDF_CHARS, ALL_PDF_CHARS = 12000, 24000  # per attachment, all attachments of one email
CTX_PDF_CHARS, CTX_PDFS = 1500, 2  # per attachment of an earlier thread message, attachments shown
FORWARDED = " (in a forwarded email, context only)"  # appended to a forwarded PDF's file name

Attachment = tuple[str, int, str]  # (file name, pages, cleaned text or "[unreadable]")
# an earlier thread message: (date, sent by Innova, body) or (..., its attachments)
Context = tuple[date, bool, str] | tuple[date, bool, str, Sequence[Attachment]]

EVENTS = (
    "order_confirmation",
    "delay_notice",
    "new_delivery_date",
    "partial_delivery",
    "shipping_notice",
    "anticipation",
    "solicitation",
    "acknowledgement",
    "cancellation",
    "quality_issue",
    "invoice_admin",
    "other",
)
ROLES = ("supplier", "forwarder", "customs", "marketing", "internal", "unknown")
REASONS = (
    "production_capacity",
    "material_shortage",
    "logistics",
    "holidays_closure",
    "customer_request",
    "quality",
    "documentation_missing",
    "admin_payment",
    "minimum_quantity",
    "none",
)
CONFIDENCES = ("high", "medium", "low")
DATE_KINDS = ("ship", "arrival", "unknown")

_DATE: dict[str, Any] = {"type": ["string", "null"]}
_NUM: dict[str, Any] = {"type": ["number", "null"]}
_STR: dict[str, Any] = {"type": ["string", "null"]}
_LINE_PROPS: dict[str, Any] = {
    "order_number": _STR,
    "item_code": _STR,
    "supplier_item_code": _STR,
    "quantity": _NUM,
    "unit": _STR,
    "old_date": _DATE,
    "new_date": _DATE,
    "date_kind": {"type": "string", "enum": list(DATE_KINDS)},
    "qty_now": _NUM,
    "date_now": _DATE,
    "qty_later": _NUM,
    "date_later": _DATE,
}
_LINE: dict[str, Any] = {
    "type": "object",
    "properties": _LINE_PROPS,
    "required": list(_LINE_PROPS),
}
_PROPS: dict[str, Any] = {
    "event_type": {"type": "string", "enum": list(EVENTS)},
    "sender_role": {"type": "string", "enum": list(ROLES)},
    "affects_delivery": {"type": "boolean"},
    "reason_category": {"type": "string", "enum": list(REASONS)},
    "reason_summary": {"type": "string"},
    "order_numbers": {"type": "array", "items": {"type": "string"}},
    "supplier_refs": {"type": "array", "items": {"type": "string"}},
    "lines": {"type": "array", "items": _LINE},
    "proposed_date": _DATE,
    "confidence": {"type": "string", "enum": list(CONFIDENCES)},
}
SCHEMA: dict[str, Any] = {"type": "object", "properties": _PROPS, "required": list(_PROPS)}

SYSTEM = """You read one email between Innova (Italian heat-pump manufacturer, buyer) and a supplier,
forwarder or other sender. Extract facts about purchase-order deliveries as JSON. Emails are in Italian or English.

event_type, choose one:
- order_confirmation: confirms order/dates WITHOUT changes (also "confirmation attached" with no other info).
- delay_notice: goods will be later than agreed, or the sender says it CANNOT meet the date.
- new_delivery_date: gives a new or adjusted date (also confirmations that change dates).
- partial_delivery: only part of the quantity ships now, or quantities are split/adjusted.
- shipping_notice: goods shipped / ready / ETA or ETD given.
- anticipation: ONLY if the new date is EARLIER than the agreed one.
- solicitation: someone asks for a date, confirmation or answer.
- acknowledgement: "thanks, will proceed", "received your instructions", no new facts.
- cancellation, quality_issue, invoice_admin, other.
sender_role: forwarder/customs for freight forwarders and customs brokers; marketing for offers, price lists,
promotions; internal for Innova colleagues; otherwise supplier or unknown.
affects_delivery: true only if this email changes WHEN or HOW MUCH goods arrive.
reason_category: the cause the sender gives for a change; "none" if no cause is given. Do not guess.
holidays_closure only if the closure is on or after the email date (ignore old boilerplate).
reason_summary: one English sentence. NEVER write people's names or email addresses.

Order numbers: Innova POs look like "25/00123", "ordine nr. 456 del 23/01/2025", "PO 1234".
A date such as 25/06/2025 is NOT an order number. Supplier's own references go in supplier_refs.
order_number (per line and in order_numbers): Innova's PO number EXACTLY as the email writes it ("1234",
"25/00123", "456 del 23/01/2025"). Do not reformat, pad or add a year. null when the email gives no Innova PO
number. The supplier's own order, confirmation or DDT numbers go in supplier_refs, never in order_number.
Never write an item code, a date or a placeholder as an order number.
lines: one entry per order line or item the email talks about. quantity = quantity concerned.
item_code = Innova's item code ONLY (usually a letter, six digits and a letter, e.g. N123456A, sometimes with a suffix);
it is a code, never a description. supplier_item_code = the supplier's own article code. Never put a supplier
code in item_code; null if not shown.
unit = the unit as written in the email (pcs, pz, kg, m, pallets, ...); null if none.
Numbers: Italian numbers use "." for thousands and "," for decimals ("1.200 pz" = 1200, "2,5 kg" = 2.5).
Output plain numbers.
old_date = previously agreed date if stated (it may be weeks in the past); new_date = the date now promised.
date_kind: ship (leaves the supplier, ETD), arrival (at Innova, ETA, delivery), unknown.
Partial: qty_now/date_now = what ships first, qty_later/date_later = the rest. Fill these ONLY when one line is
split into two deliveries; for a normal single delivery leave all four null (quantity/new_date already hold it).
Use null for anything not stated. Never invent quantities, items or dates.
Dates: output YYYY-MM-DD. Italian dates are DD/MM/YYYY. Resolve relative dates ("tomorrow", "end of next week",
"week 47") from the email date; a week number means the Monday of that ISO week, "end of week" the Friday.
proposed_date: a date the sender only PROPOSES or asks about ("can we ship on 22 Oct?"); not a promise.
confidence: how clear the email is."""

ATTACHMENTS = """

ATTACHMENTS: after "--- Email to read ---" the email may be followed by its PDF attachments, each under
"--- Attachment N: <file>, <pages> pages ---". They belong to this email: read them as part of it.
Supplier order confirmations, delivery notes (DDT) and forwarder documents list the order lines in
columns: take Innova's PO number, item code, quantity and date of each line from the column under its
header ("Vs. ordine", "Articolo", "Q.ta", "Consegna", "Data sped."). One line per order line in the
documents. If the body and an attachment disagree on a date, the body is newer: use the body's date.
A document that is Innova's own purchase order ("Ordine fornitore n. X del D") sent back holds dates
Innova asked for: they are old_date, never new_date. Text marked [unreadable] holds no facts.
Partial: if a document shows that only part of a line ships now (acconto) and the rest later (saldo),
fill qty_now/date_now and qty_later/date_later.
Earlier messages in the thread may show their own attachments ("[attachment: <file>, <pages> pages]",
e.g. Innova's purchase order with the dates Innova asked for, or an earlier confirmation). They are
context only: use them to understand which order lines the email is about and what was agreed
before (old_date), never as new_date. The same holds for an attachment whose header says
"(in a forwarded email, context only)": it belongs to an older email."""


def system_prompt(base: str | None = None) -> str:
    """v3's system prompt (or silver's exact text) plus the attachment rules."""
    return (base if base is not None else SYSTEM).rstrip() + ATTACHMENTS


QUOTE_HEADER = re.compile(
    r"^(?:-{2,}\s*(?:original message|messaggio originale)|\*?(?:from|da|von|de):\*?\s"
    r"|on .{5,120} wrote:|il .{5,120} ha scritto:)",
    re.I,
)


class _Reading(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class V3Line(_Reading):
    order_number: str | None = None
    item_code: str | None = None
    supplier_item_code: str | None = None
    quantity: float | None = None
    unit: str | None = None
    old_date: str | None = None
    new_date: str | None = None
    date_kind: Literal["ship", "arrival", "unknown"] = "unknown"
    qty_now: float | None = None
    date_now: str | None = None
    qty_later: float | None = None
    date_later: str | None = None


class V3Reading(_Reading):
    """One email's reading. Required as in the schema; values are cleaned later (`clean.py`)."""

    event_type: Literal[EVENTS]  # type: ignore[valid-type]
    sender_role: Literal[ROLES]  # type: ignore[valid-type]
    affects_delivery: bool
    reason_category: Literal[REASONS]  # type: ignore[valid-type]
    reason_summary: str
    order_numbers: list[str]
    supplier_refs: list[str]
    lines: list[V3Line]
    proposed_date: str | None
    confidence: Literal["high", "medium", "low"]


def cut(body: str | None) -> str:
    """Keep the new part of an email: drop '>' lines, stop at the first quoted-history header."""
    keep = []
    for line in (body or "").splitlines():
        stripped = line.strip()
        if QUOTE_HEADER.match(stripped):
            break
        if not stripped.startswith(">"):
            keep.append(line)
    return "\n".join(keep).strip()


QuotedSide = Literal["supplier", "own", "unknown"]
_FROM_LINE = re.compile(r"^\W*(?:from|da|von|de)\s*:", re.I)
_ADDRESS_DOMAIN = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
HEADER_LOOKAHEAD = 5  # lines after a "--- original message ---" header where its From line is


def quoted_blocks(
    body: str | None, own_domains: frozenset[str]
) -> tuple[tuple[str, QuotedSide], ...]:
    """What `cut` drops, as (text, side) blocks: each quoted-history header starts a block that
    runs to the next one, and the '>' lines before the first header are one more block. The side
    is who wrote the block, from the sender address on its header's From line (the header line
    itself, or a From/Da line just below it): `own` when the domain is one of `own_domains` (or
    a subdomain), `supplier` for any other domain, `unknown` without an address ('>' lines, a
    header that names a person only). The side keeps the domain's verdict only, never the address."""
    own = frozenset(d.lower() for d in own_domains)
    lines = (body or "").splitlines()
    starts: list[int] = []
    for i, line in enumerate(lines):
        if not QUOTE_HEADER.match(line.strip()):
            continue
        # a header right below another ("--- original message ---" then "From: ...") is the
        # same block
        if starts and all(not x.strip() for x in lines[starts[-1] + 1 : i]):
            continue
        starts.append(i)
    blocks: list[tuple[str, QuotedSide]] = []
    first = starts[0] if starts else len(lines)
    marked = [
        line.strip().lstrip(">").strip() for line in lines[:first] if line.strip().startswith(">")
    ]
    if marked:
        blocks.append(("\n".join(marked), "unknown"))
    for k, start in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(lines)
        text = "\n".join(lines[start:end]).strip()
        if text:
            blocks.append((text, _side(lines[start : min(end, start + 1 + HEADER_LOOKAHEAD)], own)))
    return tuple(blocks)


def _side(header: Sequence[str], own: frozenset[str]) -> QuotedSide:
    """The writer's side of a quoted block from its header lines (see `quoted_blocks`)."""
    for k, line in enumerate(header):
        if k and not _FROM_LINE.match(line.strip()):
            continue
        found = _ADDRESS_DOMAIN.search(line)
        if found:
            domain = found.group(1).lower()
            mine = any(domain == d or domain.endswith("." + d) for d in own)
            return "own" if mine else "supplier"
    return "unknown"


def user_prompt(
    email_date: date,
    subject: str,
    body: str,
    context: Sequence[Context],
    attachments: Sequence[Attachment] = (),
) -> tuple[str, bool, bool]:
    """The user message of silver's loop. `context` = earlier thread messages, most recent first:
    (date, sent by Innova, body[, attachments]); each context message shows at most CTX_PDFS
    attachments of CTX_PDF_CHARS. `attachments` = the email's PDFs (most relevant first), each cut
    at PDF_CHARS and all together at ALL_PDF_CHARS, shared fairly. Returns (prompt, body cut,
    a PDF cut): the two flags stay apart so v3 and v3pdf readings remain comparable."""
    parts = [
        f"Email date: {email_date.isoformat()} ({email_date.strftime('%A')})",
        f"Subject: {subject or ''}",
    ]
    if context:
        parts.append("--- Earlier messages in the thread (most recent first), context only ---")
        for c_date, by_innova, c_body, *rest in context[:N_CTX]:
            who = "Innova" if by_innova else "other party"
            parts.append(f"[{c_date.isoformat()}, from {who}] {cut(c_body)[:CTX_CHARS]}")
            for name, pages, text in (rest[0] if rest else ())[:CTX_PDFS]:
                parts.append(f"[attachment: {name}, {pages} pages] {text[:CTX_PDF_CHARS]}")
    parts.append("--- Email to read ---")
    new_part = cut(body)
    parts.append(new_part[:BODY_CHARS])
    rooms = _shares([len(text) for _, _, text in attachments], ALL_PDF_CHARS, PDF_CHARS)
    for k, ((name, pages, text), room) in enumerate(zip(attachments, rooms, strict=True), 1):
        parts.append(f"--- Attachment {k}: {name}, {pages} pages ---")
        parts.append(text[:room] if room else "[omitted: too long]")
    pdf_cut = any(len(text) > room for (_, _, text), room in zip(attachments, rooms, strict=True))
    return "\n".join(parts), len(new_part) > BODY_CHARS, pdf_cut


def _shares(lengths: Sequence[int], total: int, cap: int) -> list[int]:
    """Max-min fair split of `total` chars: short texts keep everything, what they leave goes to
    the long ones, nobody gets more than `cap`. A long first PDF can no longer crowd out the rest."""
    rooms = [0] * len(lengths)
    left = total
    by_length = sorted(range(len(lengths)), key=lengths.__getitem__)
    for j, i in enumerate(by_length):
        rooms[i] = min(lengths[i], cap, left // (len(lengths) - j))
        left -= rooms[i]
    return rooms
