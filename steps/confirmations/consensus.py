"""Two readings of the same PDFs, compared field by field. Pure and deterministic.

`agree(first, second)` returns the first reading with only what the second one confirms:
- the confirmations are paired by supplier document number, the rest by position; the lines
  of a pair must be as many and name the same items, in order. A confirmation without a
  partner, or with different lines, is not usable (`readings_disagree`): step 3 sends it to a
  check;
- per paired line, a quantity, price, discount, amount or date that both readings can use and
  that is equal is kept. One that differs, or that only one reading can use, gets the flag
  `readings_disagree`: nothing downstream uses it, and the other reading's text is kept in
  `other_reading` so both can be shown. A different unit conversion (thousands) or date kind
  (ship / delivery) flags the values that depend on it;
- Innova's order must be the same in both; if not, none is chosen (`order_ref_source`
  `ambiguous`), and the document goes to a check.

Only order confirmations are compared: the other documents are never used. The second reading
is never used on its own.

`read_twice` is the reader with the second reading: the usual one (PDFs + text layer), then one
from the text layer alone, an independent view that costs fewer tokens. Not the default: on the
real PDFs measured (28 Nov, docs/reference/pdf-reading-plan.md) it changed no verdict.
"""

from collections.abc import Sequence
from datetime import date

from steps.confirmations.grounding import squash
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationLine,
    ConfirmationReading,
    DateValue,
    NumberValue,
    OrderRef,
    PdfTextReader,
    pdf_text,
    read_confirmation,
)
from steps.shared.llm.provider import PdfJsonExtractor

NUMBER_FIELDS = ("quantity", "unit_price", "discount", "line_amount")
DATE_FIELDS = ("date", "requested_date")
CONFIRMATION = "order_confirmation"


def _usable(value: NumberValue | DateValue) -> bool:
    return value.flag == "ok" and value.value is not None


def _blank(value: NumberValue | DateValue) -> bool:
    return value.text is None or not value.text.strip()


def _same_value(a: NumberValue | DateValue, b: NumberValue | DateValue) -> bool:
    """Both readings give the same usable value, or the same text that cannot be used."""
    if _usable(a) and _usable(b):
        return a.value == b.value
    if _usable(a) or _usable(b):
        return False
    # neither can be used: the same when both wrote the same text (or nothing)
    return squash(a.text or "") == squash(b.text or "")


def _item(line: ConfirmationLine) -> tuple[str, str]:
    return (line.innova_item or "", "" if line.innova_item else squash(line.supplier_item or ""))


def _ref(ref: OrderRef | None) -> tuple[str, str] | None:
    if ref is None or not ref.number:
        return None
    return (ref.number.lstrip("0"), (ref.series or "").upper())


def agree_line(first: ConfirmationLine, second: ConfirmationLine) -> ConfirmationLine:
    """`first` with the values `second` does not confirm flagged `readings_disagree`."""
    differ: list[str] = []
    for name in (*NUMBER_FIELDS, *DATE_FIELDS):
        if not _same_value(getattr(first, name), getattr(second, name)):
            differ.append(name)
    if first.unit_converted != second.unit_converted:  # pieces or thousands
        differ += [n for n in ("quantity", "unit_price") if n not in differ]
    if first.date_kind != second.date_kind and not _blank(first.date) and "date" not in differ:
        differ.append("date")
    if not differ:
        return first
    update: dict[str, object] = {
        "disagree": differ,
        "other_reading": {name: getattr(second, name).text for name in differ},
    }
    for name in differ:
        value = getattr(first, name)
        if not _blank(value):
            update[name] = value.model_copy(update={"flag": "readings_disagree"})
    return first.model_copy(update=update)


def _unusable(doc: ConfirmationDocument) -> ConfirmationDocument:
    if not doc.usable:
        return doc  # it already has its reason
    return doc.model_copy(update={"usable": False, "unusable_reason": "readings_disagree"})


def agree_document(
    first: ConfirmationDocument, second: ConfirmationDocument | None
) -> ConfirmationDocument:
    """`first` with what `second` confirms (see the module doc). `second` None: no partner."""
    if second is None or len(first.lines) != len(second.lines):
        return _unusable(first)
    if any(_item(a) != _item(b) for a, b in zip(first.lines, second.lines, strict=True)):
        return _unusable(first)
    lines = [agree_line(a, b) for a, b in zip(first.lines, second.lines, strict=True)]
    update: dict[str, object] = {"lines": lines}
    if _ref(first.order_ref) != _ref(second.order_ref):
        update |= {"order_ref": None, "order_ref_source": "ambiguous", "disagree": ["order_ref"]}
    return first.model_copy(update=update)


def _partners(
    first: Sequence[ConfirmationDocument], second: Sequence[ConfirmationDocument]
) -> list[ConfirmationDocument | None]:
    """For each confirmation of `first`, its partner among the confirmations of `second`: the
    one with the same document number; then, for those left on both sides, by position (the
    two readings may take a different number of the header as "the" document number)."""
    ours = [d for d in first if d.doc_type == CONFIRMATION]
    left = [d for d in second if d.doc_type == CONFIRMATION]
    out: list[ConfirmationDocument | None] = [None] * len(ours)
    for i, doc in enumerate(ours):
        number = squash(doc.supplier_doc_number or "")
        for j, other in enumerate(left):
            if number and squash(other.supplier_doc_number or "") == number:
                out[i] = left.pop(j)
                break
    unpaired = [i for i, partner in enumerate(out) if partner is None]
    for i, other in zip(unpaired, left, strict=False):
        out[i] = other
    return out


def agree(first: ConfirmationReading, second: ConfirmationReading) -> ConfirmationReading:
    """`first` keeping only what `second` confirms. A second reading that failed confirms
    nothing: every confirmation of `first` becomes not usable."""
    confirmations = [d for d in first.documents if d.doc_type == CONFIRMATION]
    partners: list[ConfirmationDocument | None]
    if second.status != "ok":
        partners = [None] * len(confirmations)
    else:
        partners = _partners(first.documents, second.documents)
    by_id = {id(d): p for d, p in zip(confirmations, partners, strict=True)}
    documents = [
        agree_document(d, by_id[id(d)]) if d.doc_type == CONFIRMATION else d
        for d in first.documents
    ]
    tokens = None
    known = [t for t in (first.tokens, second.tokens) if t]
    if known:
        tokens = (sum(t[0] for t in known), sum(t[1] for t in known))
    return first.model_copy(update={"documents": documents, "tokens": tokens, "readings": 2})


def read_twice(
    pdfs: Sequence[tuple[str, bytes]],
    email_date: date,
    extractor: PdfJsonExtractor,
    timeout_s: float,
    text_of: PdfTextReader = pdf_text,
) -> ConfirmationReading:
    """`read_confirmation`, then a second reading from the text layer alone, and `agree`. The
    second call is made only when the first reading holds a usable order confirmation (nothing
    else is ever compared). A PDF without a text layer has no second view: its documents are
    not usable anyway (`no_text`)."""
    first = read_confirmation(pdfs, email_date, extractor, timeout_s, text_of=text_of)
    if first.status != "ok" or not any(d.usable for d in first.documents):
        return first
    second = read_confirmation(
        pdfs, email_date, extractor, timeout_s, retry_missing=False, text_of=text_of, view="text"
    )
    return agree(first, second)
