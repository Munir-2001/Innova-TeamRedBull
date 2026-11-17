# Step 1 · Email in: reads the text layer of a message's PDF attachments and strips what is not
#   order data.
# Input -> output: a parsed email message -> one PdfText per PDF attachment (cleaned text).
# Called by: s01_email_in/mailbox.py (parse_message).
"""PDF attachments of supplier emails: text layer (pdfplumber), a page limit, safe cleaning.

Supplier order confirmations and delivery notes carry the confirmed date per line in the PDF, not
in the body (docs/reference/pdf-attachments-report.md). **The only filter is the number of pages**
(`MAX_PAGES`, config `extract.pdf_max_pages`): a PDF with more pages is not read. It is set above
the largest relevant PDF of the real mailbox (56 pages), so it only stops catalogues. Every other
PDF is read, whatever its type.

The text layer is read page by page with pdfplumber (MIT, on pdfminer.six): it groups the
characters into lines by their position, so a table row stays on one line (item code, quantity
and date together). 14,745 of 14,748 real PDFs have a text layer. A PDF without usable text is
marked `unreadable` (an OCR step can read it later); it is never guessed. pdfplumber replaced
PyMuPDF (AGPL-3.0) after a comparison of nine libraries (docs/reference/decisions.md, 14 Nov).

Cleaning never removes a line that holds order data: an Innova item code, a date in any form
`steps/shared/dates.py` knows (the recogniser step 02 confirms dates with: dd/mm/yyyy, ISO, month
names, week numbers, relative dates), a quantity or a PO reference. Within that rule it drops:
1. terms-and-conditions pages (title in the first lines, and no line with an item code, a PO
   reference, a quantity or an explicit date: relative phrases such as "30 giorni" are common in
   terms and do not keep the page)
2. page headers / footers repeated on several pages of the same PDF (kept once)
3. legal, bank, privacy, CONAI and sanctions lines, and contact lines (phone, fax, e-mail, web)
4. empty lines; runs of 3+ spaces become 2 (the column layout stays readable)
On the real mailbox (6,148 incoming PDFs, measured with the earlier dd/mm/yyyy-only rule): 0
item codes and 0 PO references lost, 0.33% of dates and 0.06% of quantities lost, 31% of the
characters kept. That date figure counted only the dates the old rule itself recognised: to
re-measure with the shared recogniser on silver.

PDFs inside an attached email (`message/rfc822`, a forward) are `origin="forwarded"`: context,
never the email's own evidence. `relevance` ranks a message's PDFs (confirmations and delivery
notes first) for the prompt budget of step 02.

The PDF library is imported only when a PDF is read: body-only runs do not need it.
"""

import io
import logging
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from email.message import Message
from typing import Literal

from steps.shared.dates import explicit_dates, mentions_date

log = logging.getLogger("steps.s01_email_in.attachments")

MAX_PAGES = 60  # above the largest relevant PDF on the real mailbox (56 pages)
MIN_USABLE = 100  # fewer letters / digits than this: unreadable
_REF = date(2024, 1, 1)  # any date: a terms page only asks whether a date is written

ITEM = re.compile(r"(?<![A-Z0-9])(?:\d{4})?N\d{6}[A-Z](?![A-Za-z0-9])")
QTY = re.compile(r"\b\d{1,3}(?:\.\d{3})*,\d{1,3}\b|\b\d+\s?(?:pz|pcs|nr|kg|mt|m)\b", re.I)
PO_REF = re.compile(
    r"(?i)(?:v[s/]\.?\s*(?:ordine|ord\.?|rif\.?)|vostr[oia]\s*(?:ordine|ord\.?|rif)|"
    r"your\s*(?:order|ref|p\.?o)|rif\.?\s*(?:ordine|ord\.?)|ordine fornitore|order\s*no)"
    r"[^\d\n]{0,25}\d"
)
TNC_TITLE = re.compile(
    r"(?i)condizioni generali|general (terms|conditions)|terms and conditions|"
    r"allgemeine (gesch[äa]fts|liefer|verkaufs)bedingungen|conditions g[ée]n[ée]rales"
)
LEGAL = re.compile(
    r"(?i)\biban\b|\bswift\b|\bbic\b|\babi\b|\bcab\b|c/c bancario|banca\b|bank\b|"
    r"capitale sociale|cap\.\s*soc|registro (delle )?imprese|r\.e\.a\.|\brea\b|codice fiscale|"
    r"partita iva|p\.\s?iva|vat (no|number|reg)|ust-?id|tribunale|foro competente|"
    r"informativa|privacy|gdpr|regolamento \(ue\)|d\.?\s?lgs|ai sensi dell|"
    r"conai|contributo ambientale|sanzion|sanction|russia|bielorussia|belarus"
)
CONTACT = re.compile(r"(?i)\btel\b|\btel\.|telefono|phone|\bfax\b|e-?mail|\bwww\.|https?://|@")
SPACES = re.compile(r"[ \t]{3,}")
# the documents that carry the confirmed dates first, drawings / price lists / catalogues last
RELEVANT = re.compile(
    r"(?i)conferma|confirm|best[äa]tigung|accus[ée] de r[ée]ception|bolla|documento di trasporto|"
    r"lieferschein|delivery note|packing|avviso|avis|(?<![a-z])(?:ddt|awb|cmr)(?![a-z])"
)
IRRELEVANT = re.compile(r"(?i)disegn|drawing|zeichnung|listino|price ?list|preisliste|catalog")

Status = Literal["ok", "unreadable", "too_many_pages", "error"]
Origin = Literal["own", "forwarded"]


@dataclass(frozen=True)
class PdfText:
    filename: str
    n_pages: int
    status: Status
    text: str = ""  # cleaned text; empty unless status is ok
    origin: Origin = "own"  # forwarded = inside an attached email: context only


def order_data(line: str) -> bool:
    """An item code, a date, a quantity or a PO reference. The layout text puts columns side by
    side, so a bank or phone note can share a line with order data: such a line always stays."""
    return bool(ITEM.search(line) or QTY.search(line) or PO_REF.search(line) or mentions_date(line))


def _terms_only(text: str) -> bool:
    """A terms-and-conditions page with no order data on any line (only explicit dates count:
    terms are full of payment and notice periods)."""
    head = "\n".join(text.strip().splitlines()[:6])
    if not TNC_TITLE.search(head):
        return False
    return not any(
        ITEM.search(line) or PO_REF.search(line) or QTY.search(line) or explicit_dates(line, _REF)
        for line in text.splitlines()
    )


def clean_pages(pages: list[str]) -> str:
    """The cleaning rules of the module docstring; pages are marked `[page N]` when several."""
    kept = []
    for text in pages:
        if _terms_only(text):
            continue
        kept.append([line.rstrip() for line in text.splitlines()])
    on_pages = Counter(s for page in kept for s in {line.strip() for line in page} if s)
    repeated = {s for s, k in on_pages.items() if k >= 2} if len(kept) >= 2 else set()
    seen: set[str] = set()
    out = []
    for number, page in enumerate(kept, 1):
        if len(kept) > 1:
            out.append(f"[page {number}]")
        for line in page:
            s = line.strip()
            if not s:
                continue
            if not order_data(s):
                if s in repeated and s in seen:
                    continue
                seen.add(s)
                if LEGAL.search(s) or CONTACT.search(s):
                    continue
            out.append(SPACES.sub("  ", line))
    return "\n".join(out)


def unreadable(text: str) -> bool:
    """Too little text, or mostly unprintable glyphs (fonts without a character map)."""
    odd = sum(1 for ch in text if ord(ch) >= 0xE000 or ch == "�")
    return sum(ch.isalnum() for ch in text) < MIN_USABLE or odd > 0.05 * max(len(text), 1)


def read_pdf(data: bytes, filename: str, max_pages: int = MAX_PAGES) -> PdfText:
    """One PDF's cleaned text layer; a broken file is `error`, never an exception."""
    import pdfplumber  # noqa: PLC0415 - lazy: only runs that read PDFs need the library

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            n_pages = len(pdf.pages)
            if n_pages > max_pages:
                return PdfText(filename, n_pages, "too_many_pages")
            pages = [page.extract_text() or "" for page in pdf.pages]
    except Exception as exc:  # noqa: BLE001 - damaged or encrypted PDF
        log.warning("pdf not read: %s", type(exc).__name__)  # the class only, never the name
        return PdfText(filename, 0, "error")
    text = clean_pages(pages)
    if unreadable(text):
        return PdfText(filename, n_pages, "unreadable")
    return PdfText(filename, n_pages, "ok", text)


def _is_pdf(part: Message) -> bool:
    name = (part.get_filename() or "").lower()
    return part.get_content_type() == "application/pdf" or name.endswith(".pdf")


def _parts(part: Message, forwarded: bool = False) -> Iterator[tuple[Message, bool]]:
    """`Message.walk` that says whether a part sits inside an attached email."""
    yield part, forwarded
    if part.is_multipart():
        inner = forwarded or part.get_content_type() == "message/rfc822"
        for sub in part.get_payload():
            assert isinstance(sub, Message)  # noqa: S101 - a multipart payload is a list of parts
            yield from _parts(sub, inner)


def pdf_attachments(msg: Message, max_pages: int = MAX_PAGES) -> tuple[PdfText, ...]:
    """Every PDF part of the message, in message order, with or without a Content-Disposition
    header (56 incoming PDFs of the real mailbox have none); those inside an attached email are
    `forwarded`."""
    out = []
    for part, forwarded in _parts(msg):
        if not _is_pdf(part):
            continue
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        pdf = read_pdf(data, str(part.get_filename() or "attachment.pdf"), max_pages)
        out.append(replace(pdf, origin="forwarded") if forwarded else pdf)
    return tuple(out)


def own_pdf_text(pdfs: Iterable[PdfText]) -> str:
    """The text dates and quantities are confirmed against: the email's own PDFs only. A
    forwarded PDF is context: an old date in it must never pass as a new promise."""
    return "\n".join(p.text for p in pdfs if p.origin == "own")


def relevance(pdf: PdfText) -> int:
    """Higher first: order confirmations, delivery notes and forwarder documents (by file name or
    the first lines), then the rest, then drawings, price lists and catalogues; unread PDFs last."""
    if pdf.status != "ok":
        return 0
    head = pdf.filename + "\n" + pdf.text[:500]
    if RELEVANT.search(head):
        return 3
    return 1 if IRRELEVANT.search(head) else 2
