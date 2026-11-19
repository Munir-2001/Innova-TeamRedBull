"""Read one email's confirmation PDFs with the PDF extractor and normalize every value.

Nothing is stored here (step 3). Wrong answers from the model never raise: they become a status.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ValidationError

from steps.confirmations.normalize import (
    DateKind,
    Flag,
    Style,
    clean_currency,
    date_kind_from_label,
    is_innova_item,
    normalize_unit,
    number_style,
    parse_date,
    parse_number,
    parse_order_ref,
    ref_label_kind,
)
from steps.confirmations.prompt import PROMPT_VERSION, SYSTEM, user_text
from steps.confirmations.schema import (
    EVIDENCE_MAX,
    READING_SCHEMA,
    DocType,
    RawDocument,
    RawLine,
    RawOrderRef,
    RawReading,
)
from steps.s01_email_in.attachments import PdfText, relevance
from steps.shared.dates import explicit_dates
from steps.shared.llm.haiku import HaikuError
from steps.shared.llm.provider import PdfExtractionError, PdfJsonExtractor

Status = Literal["ok", "invalid_json", "schema_error", "extractor_error", "no_pdf"]
ItemFix = Literal["swapped", "no_innova_code"]
# label = one readable reference with a customer label; only_one = no labels, one readable
# reference; ambiguous = more than one candidate; none = no readable candidate
OrderRefSource = Literal["label", "only_one", "ambiguous", "none"]
MAX_PDFS = 3
NUMBER_FIELDS = ("quantity_text", "unit_price_text", "discount_text", "line_amount_text")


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
    label: str | None = None
    number: str | None
    series: str | None
    order_date: date | None
    year: int | None
    flag: Flag


class ConfirmationLine(BaseModel):
    order_ref: OrderRef | None
    innova_item: str | None
    supplier_item: str | None
    item_fix: ItemFix | None  # swapped = the two codes came back in each other's place
    quantity: NumberValue
    unit_text: str | None
    unit: str | None
    unit_price: NumberValue
    discount: NumberValue
    line_amount: NumberValue
    date: DateValue
    date_label: str | None
    date_kind: DateKind
    date_kind_source: Literal["label", "model"]
    requested_date: DateValue
    evidence: str | None
    coerced: dict[str, str]  # field -> from_number | out_of_enum (schema tolerance)


class ConfirmationDocument(BaseModel):
    doc_type: DocType
    supplier_doc_number: str | None
    doc_date: DateValue
    revision_text: str | None
    order_refs: list[OrderRef]  # every header reference, with its label
    order_ref: OrderRef | None  # Innova's order, chosen in code (`choose_order_ref`)
    order_ref_source: OrderRefSource
    currency_text: str | None
    number_style: Style | None
    lines: list[ConfirmationLine]
    coerced: dict[str, str]


class ConfirmationReading(BaseModel):
    status: Status
    prompt_version: str = PROMPT_VERSION
    model: str
    n_pdfs: int
    # the exception class, plus ":<reason>" for a HaikuError (a type and a status code only);
    # never its message
    error_type: str | None = None
    error_fields: list[str] = []  # "path: error type" per schema error, never the values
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


def _order_ref(text: str, label: str | None = None) -> OrderRef:
    parsed = parse_order_ref(text)
    if parsed is None:
        return OrderRef(
            text=text,
            label=label,
            number=None,
            series=None,
            order_date=None,
            year=None,
            flag="unparsed",
        )
    return OrderRef(
        text=text,
        label=label,
        number=parsed.number,
        series=parsed.series,
        order_date=parsed.order_date,
        year=parsed.year,
        flag="ok",
    )


def choose_order_ref(refs: Sequence[OrderRef]) -> tuple[OrderRef | None, OrderRefSource]:
    """Innova's order among the header references, by label (`normalize.ref_label_kind`).

    Readable references with a supplier label are dropped. One readable reference with a customer
    label: that one ("label"). No customer label and one readable reference left, written without
    a label: that one ("only_one"). Otherwise none: "ambiguous" when candidates remain, "none"
    when nothing readable is left. The same number written twice counts once."""
    readable = [r for r in refs if r.number is not None]
    kinds = [ref_label_kind(r.label) for r in readable]
    customer = _distinct(r for r, k in zip(readable, kinds, strict=True) if k == "customer")
    if customer:
        return (customer[0], "label") if len(customer) == 1 else (None, "ambiguous")
    left = [r for r, k in zip(readable, kinds, strict=True) if k != "supplier"]
    if not left:
        return None, "none"
    distinct = _distinct(left)
    if len(distinct) == 1 and all(not (r.label or "").strip() for r in left):
        return distinct[0], "only_one"
    return None, "ambiguous"


def _distinct(refs: Iterable[OrderRef]) -> list[OrderRef]:
    """First of each (number, series)."""
    seen: dict[tuple[str | None, str | None], OrderRef] = {}
    for ref in refs:
        seen.setdefault((ref.number, ref.series), ref)
    return list(seen.values())


def _header_refs(raw: Sequence[RawOrderRef]) -> list[OrderRef]:
    return [_order_ref(r.text, r.label) for r in raw if r.text and r.text.strip()]


def _number(text: str | None, style: Style | None, from_number: bool) -> NumberValue:
    """A JSON number became `str(value)`: always "." decimal, flagged `from_number`."""
    value, flag = parse_number(text, "en" if from_number else style)
    if from_number and flag == "ok":
        flag = "from_number"
    return NumberValue(text=text, value=value, flag=flag)


def _date(
    text: str | None, email_date: date, from_number: bool = False, evidence: str | None = None
) -> DateValue:
    """`evidence` given: a missing date that the evidence shows is flagged, never filled."""
    value, flag = parse_date(text, email_date)
    if from_number and flag == "ok":
        flag = "from_number"
    elif flag == "missing" and evidence and explicit_dates(evidence, email_date):
        flag = "missing_but_in_evidence"
    return DateValue(text=text, value=value, flag=flag)


def _items(
    innova: str | None, supplier: str | None
) -> tuple[str | None, str | None, ItemFix | None]:
    innova = innova.strip() if innova and innova.strip() else None
    supplier = supplier.strip() if supplier and supplier.strip() else None
    if is_innova_item(innova):
        return innova, supplier, None
    if is_innova_item(supplier):
        return supplier, innova, "swapped"
    if innova and supplier and innova.upper() == supplier.upper():
        innova = None  # the supplier's code copied into both fields: there is no Innova code
    return innova, supplier, "no_innova_code"


def _line(raw: RawLine, style: Style | None, email_date: date) -> ConfirmationLine:
    innova, supplier, fix = _items(raw.innova_item, raw.supplier_item)
    label_kind = date_kind_from_label(raw.date_label)
    evidence = raw.evidence[:EVIDENCE_MAX] if raw.evidence else None
    num = {f: raw.coerced.get(f) == "from_number" for f in NUMBER_FIELDS}
    return ConfirmationLine(
        order_ref=_order_ref(raw.innova_order_ref) if raw.innova_order_ref else None,
        innova_item=innova,
        supplier_item=supplier,
        item_fix=fix,
        quantity=_number(raw.quantity_text, style, num["quantity_text"]),
        unit_text=raw.unit_text,
        unit=normalize_unit(raw.unit_text),
        unit_price=_number(raw.unit_price_text, style, num["unit_price_text"]),
        discount=_number(raw.discount_text, style, num["discount_text"]),
        line_amount=_number(raw.line_amount_text, style, num["line_amount_text"]),
        date=_date(
            raw.date_text, email_date, raw.coerced.get("date_text") == "from_number", evidence
        ),
        date_label=raw.date_label,
        date_kind=label_kind or raw.date_kind,
        date_kind_source="label" if label_kind else "model",
        requested_date=_date(
            raw.requested_date_text,
            email_date,
            raw.coerced.get("requested_date_text") == "from_number",
        ),
        evidence=evidence,
        coerced=raw.coerced,
    )


def _document(raw: RawDocument, email_date: date) -> ConfirmationDocument:
    style = number_style(  # JSON numbers say nothing about the document's style
        getattr(line, f) for line in raw.lines for f in NUMBER_FIELDS if f not in line.coerced
    )
    refs = _header_refs(raw.innova_order_refs)
    chosen, source = choose_order_ref(refs)
    return ConfirmationDocument(
        doc_type=raw.doc_type,
        supplier_doc_number=raw.supplier_doc_number,
        doc_date=_date(
            raw.supplier_doc_date_text,
            email_date,
            raw.coerced.get("supplier_doc_date_text") == "from_number",
        ),
        revision_text=raw.revision_text,
        order_refs=refs,
        order_ref=chosen,
        order_ref_source=source,
        currency_text=clean_currency(raw.currency_text),
        number_style=style,
        lines=[_line(line, style, email_date) for line in raw.lines],
        coerced=raw.coerced,
    )


def _error_fields(exc: ValidationError) -> list[str]:
    """Where and what, never the input: "documents.0.lines.2.quantity_text: string_type"."""
    return [
        f"{'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['type']}"
        for err in exc.errors(include_input=False, include_url=False)
    ]


def _error_type(exc: Exception) -> str:
    """The class name; a `HaikuError` adds its reason, so a refusal, a cut answer and a 429 can
    be told apart."""
    name = type(exc).__name__
    return f"{name}:{exc.reason}" if isinstance(exc, HaikuError) else name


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
    except (PdfExtractionError, HaikuError) as exc:
        return ConfirmationReading(
            status="extractor_error", error_type=_error_type(exc), model=model, n_pdfs=n_pdfs
        )
    tokens = getattr(extractor, "last_tokens", None)
    try:
        payload = json.loads(raw)
    except ValueError:
        return ConfirmationReading(status="invalid_json", tokens=tokens, model=model, n_pdfs=n_pdfs)
    try:
        reading = RawReading.model_validate(payload)
    except ValidationError as exc:
        return ConfirmationReading(
            status="schema_error",
            error_fields=_error_fields(exc),
            tokens=tokens,
            model=model,
            n_pdfs=n_pdfs,
        )
    documents = [_document(d, email_date) for d in reading.documents]
    return ConfirmationReading(
        status="ok", tokens=tokens, documents=documents, model=model, n_pdfs=n_pdfs
    )
