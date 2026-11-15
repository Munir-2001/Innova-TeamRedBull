"""Read one email's confirmation PDFs with the PDF extractor and normalize every value.

Nothing is stored here (step 3). Wrong answers from the model never raise: they become a status.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

import httpx
from pydantic import BaseModel, ValidationError

from steps.confirmations.normalize import (
    Flag,
    Style,
    normalize_unit,
    number_style,
    parse_date,
    parse_number,
    parse_order_ref,
)
from steps.confirmations.prompt import PROMPT_VERSION, SYSTEM, user_text
from steps.confirmations.schema import (
    EVIDENCE_MAX,
    READING_SCHEMA,
    DateKind,
    DocType,
    RawDocument,
    RawLine,
    RawReading,
)
from steps.s01_email_in.attachments import PdfText, relevance
from steps.shared.llm.anthropic import PdfExtractionError, PdfJsonExtractor

Status = Literal["ok", "invalid_json", "schema_error", "extractor_error", "no_pdf"]
MAX_PDFS = 3


class NumberValue(BaseModel):
    text: str | None
    value: Decimal | None
    flag: Flag


class DateValue(BaseModel):
    text: str | None
    value: date | None
    flag: Flag


class OrderRef(BaseModel):
    text: str
    number: str | None
    series: str | None
    order_date: date | None
    flag: Flag


class ConfirmationLine(BaseModel):
    order_ref: OrderRef | None
    innova_item: str | None
    supplier_item: str | None
    quantity: NumberValue
    unit_text: str | None
    unit: str | None
    unit_price: NumberValue
    discount: NumberValue
    line_amount: NumberValue
    date: DateValue
    date_label: str | None
    date_kind: DateKind
    requested_date: DateValue
    evidence: str | None


class ConfirmationDocument(BaseModel):
    doc_type: DocType
    supplier_doc_number: str | None
    doc_date: DateValue
    revision_text: str | None
    order_refs: list[OrderRef]
    currency_text: str | None
    number_style: Style | None
    lines: list[ConfirmationLine]


class ConfirmationReading(BaseModel):
    status: Status
    prompt_version: str = PROMPT_VERSION
    model: str
    n_pdfs: int
    error_type: str | None = None  # the exception class only, never its message
    tokens: tuple[int, int] | None = None
    documents: list[ConfirmationDocument] = []


def select_pdfs(
    pdfs: Sequence[PdfText], data: Mapping[str, bytes], max_pdfs: int = MAX_PDFS
) -> list[tuple[str, bytes]]:
    """The email's own PDFs worth sending, most relevant first: no forwarded ones, none too long or
    broken, no drawings / price lists / catalogues (relevance 1). Scans (unreadable text layer) are
    kept: the model reads the image."""
    keep = [
        (i, pdf)
        for i, pdf in enumerate(pdfs)
        if pdf.origin == "own"
        and pdf.status not in ("too_many_pages", "error")
        and relevance(pdf) != 1
        and pdf.filename in data
    ]
    keep.sort(key=lambda ip: (-relevance(ip[1]), ip[0]))
    return [(pdf.filename, data[pdf.filename]) for _, pdf in keep[:max_pdfs]]


def _order_ref(text: str) -> OrderRef:
    parsed = parse_order_ref(text)
    if parsed is None:
        return OrderRef(text=text, number=None, series=None, order_date=None, flag="unparsed")
    number, series, when = parsed
    return OrderRef(text=text, number=number, series=series, order_date=when, flag="ok")


def _number(text: str | None, style: Style | None) -> NumberValue:
    value, flag = parse_number(text, style)
    return NumberValue(text=text, value=value, flag=flag)


def _date(text: str | None, email_date: date) -> DateValue:
    value, flag = parse_date(text, email_date)
    return DateValue(text=text, value=value, flag=flag)


def _line(raw: RawLine, style: Style | None, email_date: date) -> ConfirmationLine:
    return ConfirmationLine(
        order_ref=_order_ref(raw.innova_order_ref) if raw.innova_order_ref else None,
        innova_item=raw.innova_item.strip() if raw.innova_item else None,
        supplier_item=raw.supplier_item.strip() if raw.supplier_item else None,
        quantity=_number(raw.quantity_text, style),
        unit_text=raw.unit_text,
        unit=normalize_unit(raw.unit_text),
        unit_price=_number(raw.unit_price_text, style),
        discount=_number(raw.discount_text, style),
        line_amount=_number(raw.line_amount_text, style),
        date=_date(raw.date_text, email_date),
        date_label=raw.date_label,
        date_kind=raw.date_kind,
        requested_date=_date(raw.requested_date_text, email_date),
        evidence=raw.evidence[:EVIDENCE_MAX] if raw.evidence else None,
    )


def _document(raw: RawDocument, email_date: date) -> ConfirmationDocument:
    style = number_style(
        t
        for line in raw.lines
        for t in (
            line.quantity_text,
            line.unit_price_text,
            line.discount_text,
            line.line_amount_text,
        )
    )
    return ConfirmationDocument(
        doc_type=raw.doc_type,
        supplier_doc_number=raw.supplier_doc_number,
        doc_date=_date(raw.supplier_doc_date_text, email_date),
        revision_text=raw.revision_text,
        order_refs=[_order_ref(r) for r in raw.innova_order_refs],
        currency_text=raw.currency_text,
        number_style=style,
        lines=[_line(line, style, email_date) for line in raw.lines],
    )


def read_confirmation(
    pdfs: Sequence[tuple[str, bytes]],
    email_date: date,
    extractor: PdfJsonExtractor,
    timeout_s: float,
) -> ConfirmationReading:
    """One extractor call on the selected PDFs, validated and normalized. The PDFs go out under
    neutral names (attachment-1.pdf, ...): file names can carry supplier names."""
    model, n_pdfs = extractor.model, len(pdfs)
    if not pdfs:
        return ConfirmationReading(status="no_pdf", model=model, n_pdfs=n_pdfs)
    named = [(f"attachment-{i}.pdf", data) for i, (_, data) in enumerate(pdfs, 1)]
    try:
        raw = extractor.extract_json_pdfs(
            SYSTEM, user_text(email_date), named, READING_SCHEMA, timeout_s
        )
    except (PdfExtractionError, httpx.HTTPError) as exc:
        return ConfirmationReading(
            status="extractor_error", error_type=type(exc).__name__, model=model, n_pdfs=n_pdfs
        )
    tokens = getattr(extractor, "last_tokens", None)
    try:
        payload = json.loads(raw)
    except ValueError:
        return ConfirmationReading(status="invalid_json", tokens=tokens, model=model, n_pdfs=n_pdfs)
    try:
        reading = RawReading.model_validate(payload)
    except ValidationError:
        return ConfirmationReading(status="schema_error", tokens=tokens, model=model, n_pdfs=n_pdfs)
    documents = [_document(d, email_date) for d in reading.documents]
    return ConfirmationReading(
        status="ok", tokens=tokens, documents=documents, model=model, n_pdfs=n_pdfs
    )
