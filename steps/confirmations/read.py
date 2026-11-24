"""Read one email's confirmation PDFs with the PDF extractor and normalize every value.

Nothing is stored here (step 3). Wrong answers from the model never raise: they become a status.

Both checks below use the raw text layer of the PDFs sent (pdfplumber, pages joined), never the
cleaned text of `attachments.read_pdf`: cleaning cannot cause a false alarm.

Values check (deterministic): every value of a line (codes, quantity, prices, discount, amount,
dates; not the evidence) must be written in that text, compared without spaces and case. An
Innova code that is not: the longest code of the same base that is written is used
(`not_in_pdf_base_used`), else it is dropped (`not_in_pdf_dropped`). Any other value that is not:
its flag is `not_in_pdf` and the document is not usable (`values_not_in_pdf`).

Lines check (deterministic): every Innova item code in the PDFs' own text layer must appear in
some line read (its Innova item, supplier item or evidence). A code missing means lines were
skipped: the documents are not usable (`codes_missing`) and step 3 must send them to a check,
never treat them as "all ok". With `retry_missing` the reading is asked once more, naming the
missing codes; the second reading is kept only when fewer codes are missing.
"""

import io
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ValidationError

from steps.confirmations.normalize import (
    THOUSAND,
    DateKind,
    Flag,
    Style,
    clean_currency,
    codes_with_base,
    date_kind_from_label,
    full_code_in,
    innova_base,
    innova_bases_in,
    innova_code,
    is_thousand_unit,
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
from steps.s01_email_in.attachments import MAX_PAGES, PdfText, relevance, unreadable
from steps.shared.dates import ISO, NUMERIC, explicit_dates
from steps.shared.llm.haiku import HaikuError
from steps.shared.llm.provider import PdfExtractionError, PdfJsonExtractor

Status = Literal["ok", "invalid_json", "schema_error", "extractor_error", "no_pdf"]
ItemFix = Literal[
    "swapped",
    "no_innova_code",
    "drawing_suffix_stripped",
    "from_evidence",
    "not_in_pdf_base_used",
    "not_in_pdf_dropped",
]
# ok = every Innova code of the PDF text is in a line read; codes_missing = some are not;
# no_text = a PDF sent has no readable text layer (a scan): nothing could be checked there;
# not_checked = there is no reading to check (the call failed or the answer was not valid)
LinesCheck = Literal["ok", "codes_missing", "no_text", "not_checked"]
UnusableReason = Literal[
    "not_a_confirmation", "no_lines", "codes_missing", "no_text", "values_not_in_pdf"
]
# the line fields whose text must be written in the PDF (the evidence is not checked)
CHECKED_NUMBERS = {
    "quantity_text": "quantity",
    "unit_price_text": "unit_price",
    "discount_text": "discount",
    "line_amount_text": "line_amount",
}
CHECKED_DATES = {"date_text": "date", "requested_date_text": "requested_date"}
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
    # swapped = the two codes came back in each other's place; drawing_suffix_stripped = "-02" /
    # "_05" after the code dropped; from_evidence = the full code taken from the line's evidence
    item_fix: ItemFix | None
    quantity: NumberValue  # in pieces: a thousands unit (TH) is already multiplied by 1000
    unit_text: str | None
    unit: str | None
    unit_converted: Literal["TH"] | None = None  # quantity x 1000, unit NR
    unit_price: NumberValue  # as written (per thousand when unit_converted)
    unit_price_per_piece: Decimal | None = None  # unit price / 1000, only when unit_converted
    discount: NumberValue
    line_amount: NumberValue
    date: DateValue
    date_label: str | None
    date_kind: DateKind
    date_kind_source: Literal["label", "model"]
    requested_date: DateValue
    evidence: str | None
    coerced: dict[str, str]  # field -> from_number | out_of_enum (schema tolerance)
    not_in_pdf: list[str] = []  # names of the raw fields whose text the PDF does not show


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
    # False: step 3 does not compare the lines (they are kept to be looked at)
    usable: bool = False
    unusable_reason: UnusableReason | None = None
    lines_check: LinesCheck = "not_checked"
    missing_codes: list[str] = []  # Innova code bases in the PDF text with no line read
    values_checked: bool = False  # False when a PDF had no text: values not checked


class ConfirmationReading(BaseModel):
    status: Status
    prompt_version: str = PROMPT_VERSION
    model: str
    n_pdfs: int
    # the exception class, plus ":<reason>" for an error that carries one (`HaikuError`,
    # `PdfExtractionError`): "HaikuError:max_tokens", ":refusal", ":no_tool_use"; never a message
    error_type: str | None = None
    error_fields: list[str] = []  # "path: error type" per schema error, never the values
    tokens: tuple[int, int] | None = None  # both calls added up when retried
    documents: list[ConfirmationDocument] = []
    lines_check: LinesCheck = "not_checked"
    missing_codes: list[str] = []
    retried_too_long: bool = False  # the first answer was cut at max_tokens: asked once more
    retried: bool = False  # a second reading was asked for the missing codes
    retry_kept: bool = False  # ... and kept, because fewer codes were missing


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

    Readable references with a supplier label, or a standing / blanket order label ("Rif. ordine
    aperto"), are dropped first; "only_one" is judged on what is left. One readable reference
    with a customer label: that one ("label"). No customer label and one readable reference
    left, written without a label: that one ("only_one"). Otherwise none: "ambiguous" when
    candidates remain, "none" when nothing readable is left. The same number written twice
    counts once."""
    readable = [r for r in refs if r.number is not None]
    kinds = [ref_label_kind(r.label) for r in readable]
    readable = [r for r, k in zip(readable, kinds, strict=True) if k != "discard"]
    kinds = [k for k in kinds if k != "discard"]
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
    innova: str | None, supplier: str | None, evidence: str | None = None
) -> tuple[str | None, str | None, ItemFix | None]:
    """Innova and supplier item. In order: a clean Innova code where it belongs; a code in the
    supplier field ("swapped"); then, when there is no code or only a drawing-suffixed one, the
    one full code of the evidence with the same base ("from_evidence")."""
    innova = innova.strip() if innova and innova.strip() else None
    supplier = supplier.strip() if supplier and supplier.strip() else None
    code, code_fix = innova_code(innova)
    fix: ItemFix | None = code_fix
    if code is None:
        other, other_fix = innova_code(supplier)
        if other is not None:
            code, fix, supplier, innova = other, other_fix or "swapped", innova, None
    if code is None or fix == "drawing_suffix_stripped":
        full = full_code_in(evidence, innova_base(code) if code else None)
        if full is not None:
            return full, supplier, "from_evidence"
    if code is not None:
        return code, supplier, fix
    if innova and supplier and innova.upper() == supplier.upper():
        innova = None  # the supplier's code copied into both fields: there is no Innova code
    return innova, supplier, "no_innova_code"


def _line(raw: RawLine, style: Style | None, email_date: date) -> ConfirmationLine:
    evidence = raw.evidence[:EVIDENCE_MAX] if raw.evidence else None
    innova, supplier, fix = _items(raw.innova_item, raw.supplier_item, evidence)
    label_kind = date_kind_from_label(raw.date_label)
    num = {f: raw.coerced.get(f) == "from_number" for f in NUMBER_FIELDS}
    quantity = _number(raw.quantity_text, style, num["quantity_text"])
    unit_price = _number(raw.unit_price_text, style, num["unit_price_text"])
    thousands = is_thousand_unit(raw.unit_text)
    if thousands and quantity.value is not None:
        quantity = quantity.model_copy(update={"value": quantity.value * THOUSAND})
    per_piece = unit_price.value / THOUSAND if thousands and unit_price.value is not None else None
    return ConfirmationLine(
        order_ref=_order_ref(raw.innova_order_ref) if raw.innova_order_ref else None,
        innova_item=innova,
        supplier_item=supplier,
        item_fix=fix,
        quantity=quantity,
        unit_text=raw.unit_text,
        unit=normalize_unit(raw.unit_text),
        unit_converted="TH" if thousands else None,
        unit_price=unit_price,
        unit_price_per_piece=per_piece,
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
    """The class name, plus the error's reason when it has one (`HaikuError`,
    `PdfExtractionError`), so a refusal, a cut answer and a 429 can be told apart."""
    name = type(exc).__name__
    reason = getattr(exc, "reason", None)
    return f"{name}:{reason}" if reason else name


def _cut_off(error_type: str | None) -> bool:
    """The answer stopped at the output limit (`max_tokens`), whichever provider said so."""
    return bool(error_type) and str(error_type).endswith(":max_tokens")


PdfTextReader = Callable[[bytes], str | None]


def pdf_text(data: bytes) -> str | None:
    """The PDF's raw text layer (pdfplumber, pages joined, nothing removed); None when it is
    broken, too long or has no readable text (a scan)."""
    import pdfplumber  # noqa: PLC0415 - lazy: only runs that read PDFs need the library

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PAGES:
                return None
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception:  # noqa: BLE001 - damaged or encrypted PDF: nothing to check
        return None
    return None if unreadable(text) else text


_SPACE = re.compile(r"\s+")


def _squash(text: str) -> str:
    """Compared without spaces and case."""
    return _SPACE.sub("", text).casefold()


def _in_pdf(value: str | None, squashed: str) -> bool:
    return not value or not value.strip() or _squash(value) in squashed


def _checked_code(
    line: ConfirmationLine, text: str, squashed: str
) -> tuple[str | None, ItemFix | None]:
    code = line.innova_item
    if code is None or _in_pdf(code, squashed):
        return code, line.item_fix
    base = innova_base(code)
    if base is not None:
        in_evidence = codes_with_base(line.evidence, base)
        written = codes_with_base(text, base)
        preferred = [c for c in written if c in in_evidence] or written
        if preferred:
            return preferred[0], "not_in_pdf_base_used"
    return None, "not_in_pdf_dropped"


def dates_in_text(text: str) -> set[date]:
    """The dates written in full (with the year) in a text: "18/11/2024", "18.11.24",
    "2024-11-18". A day and month alone ("18/11") do not count: they could fit any year."""
    found = (m.group(0) for pattern in (NUMERIC, ISO) for m in pattern.finditer(text))
    return {d for written in found for d in explicit_dates(written, date.min)}


def _date_in_pdf(value: DateValue, squashed: str, text_dates: set[date]) -> bool:
    """A date is in the PDF when its text is, or when the DATE is written in full in the text:
    "18/11/2024 00:00:00" is found although pdfplumber puts the time elsewhere."""
    if _in_pdf(value.text, squashed):
        return True
    return value.flag == "ok" and value.value is not None and value.value in text_dates


def check_values(
    line: ConfirmationLine, text: str, text_dates: set[date] | None = None
) -> ConfirmationLine:
    """The line with every value checked against the PDF text (see the module docstring).
    Dates are also found by their value (`dates_in_text`, computed once per text when given)."""
    squashed = _squash(text)
    if text_dates is None:
        text_dates = dates_in_text(text)
    missing: list[str] = []
    update: dict[str, object] = {}
    code, fix = _checked_code(line, text, squashed)
    if fix != line.item_fix:
        missing.append("innova_item")
        update |= {"innova_item": code, "item_fix": fix}
    if not _in_pdf(line.supplier_item, squashed):
        missing.append("supplier_item")
    for raw_field, name in CHECKED_NUMBERS.items():
        number: NumberValue = getattr(line, name)
        if not _in_pdf(number.text, squashed):
            missing.append(raw_field)
            update[name] = number.model_copy(update={"flag": "not_in_pdf"})
    for raw_field, name in CHECKED_DATES.items():
        when: DateValue = getattr(line, name)
        if not _date_in_pdf(when, squashed, text_dates):
            missing.append(raw_field)
            update[name] = when.model_copy(update={"flag": "not_in_pdf"})
    if not missing:
        return line
    return line.model_copy(update=update | {"not_in_pdf": missing})


def _covered(documents: Sequence[ConfirmationDocument]) -> set[str]:
    """The code bases the lines read show, in any of their code fields or the evidence."""
    out: set[str] = set()
    for doc in documents:
        for line in doc.lines:
            for text in (line.innova_item, line.supplier_item, line.evidence):
                out |= innova_bases_in(text)
    return out


def check_lines(
    texts: Sequence[str | None], documents: Sequence[ConfirmationDocument]
) -> tuple[LinesCheck, list[str]]:
    """codes_missing (with the bases, sorted) when a code of the text has no line; else no_text
    when a PDF had no text to check; else ok. One email's PDFs are checked together: the model
    does not say which PDF a document came from."""
    in_text = set().union(*(innova_bases_in(t) for t in texts if t))
    missing = sorted(in_text - _covered(documents))
    if missing:
        return "codes_missing", missing
    if not texts or any(not t for t in texts):
        return "no_text", []
    return "ok", []


def _values_wrong(doc: ConfirmationDocument) -> bool:
    """A value other than the Innova code (fixed or dropped) is not in the PDF."""
    return any(f != "innova_item" for line in doc.lines for f in line.not_in_pdf)


def _with_check(
    doc: ConfirmationDocument, check: LinesCheck, missing: list[str]
) -> ConfirmationDocument:
    reason: UnusableReason | None = None
    if doc.doc_type != "order_confirmation":
        reason = "not_a_confirmation"
    elif not doc.lines:
        reason = "no_lines"
    elif check == "codes_missing":
        reason = "codes_missing"
    elif check == "no_text":
        reason = "no_text"  # without text nothing can be verified
    elif _values_wrong(doc):
        reason = "values_not_in_pdf"
    return doc.model_copy(
        update={
            "usable": reason is None,
            "unusable_reason": reason,
            "lines_check": check,
            "missing_codes": missing,
        }
    )


def _call(
    named: Sequence[tuple[str, bytes]],
    email_date: date,
    extractor: PdfJsonExtractor,
    timeout_s: float,
    missing_codes: Sequence[str] = (),
    too_long: bool = False,
) -> ConfirmationReading:
    """One extractor call, validated and normalized (no lines check yet). The tokens are kept
    also when the answer is discarded (the extractor counts them before raising)."""
    model, n_pdfs = extractor.model, len(named)
    try:
        raw = extractor.extract_json_pdfs(
            SYSTEM, user_text(email_date, missing_codes, too_long), named, READING_SCHEMA, timeout_s
        )
    except (PdfExtractionError, HaikuError) as exc:
        return ConfirmationReading(
            status="extractor_error",
            error_type=_error_type(exc),
            tokens=getattr(extractor, "last_tokens", None),
            model=model,
            n_pdfs=n_pdfs,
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


def _add_tokens(*tokens: tuple[int, int] | None) -> tuple[int, int] | None:
    known = [t for t in tokens if t]
    return (sum(t[0] for t in known), sum(t[1] for t in known)) if known else None


def _checked(reading: ConfirmationReading, texts: Sequence[str | None]) -> ConfirmationReading:
    """Values first (they may fix or drop an Innova code), then the lines. With a PDF without
    text the values are not checked: the document is not usable anyway (`no_text`)."""
    documents = list(reading.documents)
    if texts and all(texts):
        text = "\n".join(t for t in texts if t)
        text_dates = dates_in_text(text)
        documents = [
            d.model_copy(
                update={
                    "lines": [check_values(x, text, text_dates) for x in d.lines],
                    "values_checked": True,
                }
            )
            for d in documents
        ]
    check, missing = check_lines(texts, documents)
    documents = [_with_check(d, check, missing) for d in documents]
    return reading.model_copy(
        update={"documents": documents, "lines_check": check, "missing_codes": missing}
    )


def read_confirmation(
    pdfs: Sequence[tuple[str, bytes]],
    email_date: date,
    extractor: PdfJsonExtractor,
    timeout_s: float,
    retry_missing: bool = True,
    text_of: PdfTextReader = pdf_text,
) -> ConfirmationReading:
    """One extractor call on the selected PDFs; two when the answer is cut at max_tokens (asked
    again for short evidence), or when `retry_missing` and codes are missing (never both),
    validated, normalized and checked against the PDFs' raw text (`text_of`, pdfplumber by
    default).
    The PDFs go out under neutral names (attachment-1.pdf, ...): file names can carry supplier
    names."""
    if not pdfs:
        return ConfirmationReading(status="no_pdf", model=extractor.model, n_pdfs=0)
    named = [(f"attachment-{i}.pdf", data) for i, (_, data) in enumerate(pdfs, 1)]
    first = _call(named, email_date, extractor, timeout_s)
    if _cut_off(first.error_type):
        # cut off: once more, asking for short evidence; no codes retry after this one
        second = _call(named, email_date, extractor, timeout_s, too_long=True)
        tokens = _add_tokens(first.tokens, second.tokens)
        second = second.model_copy(update={"tokens": tokens, "retried_too_long": True})
        if second.status != "ok":
            return second
        return _checked(second, [text_of(data) for _, data in pdfs])
    if first.status != "ok":
        return first
    texts = [text_of(data) for _, data in pdfs]
    first = _checked(first, texts)
    if not (retry_missing and first.lines_check == "codes_missing"):
        return first
    second = _call(named, email_date, extractor, timeout_s, first.missing_codes)
    tokens = _add_tokens(first.tokens, second.tokens)
    if second.status == "ok":
        second = _checked(second, texts)
        if len(second.missing_codes) < len(first.missing_codes):
            return second.model_copy(update={"tokens": tokens, "retried": True, "retry_kept": True})
    return first.model_copy(update={"tokens": tokens, "retried": True})
