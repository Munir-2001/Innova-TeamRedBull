"""What Haiku returns for a confirmation PDF: Pydantic models and the forced tool's JSON schema.

Every value is text, copied as written in the document; `normalize.py` converts it in code.
No field holds names, emails, phone numbers or signatures.

Tolerance: a JSON number in a text field becomes its `str()`, and a value outside the enum of
`doc_type` / `date_kind` becomes "other" / "unknown". Both are recorded in `coerced`
(field -> "from_number" | "out_of_enum"), which is ours, not part of the model's schema.
An `innova_order_refs` item in the conf-v2 shape (a plain string or number) becomes
`{text, label: null}`.

Cleaning: a text that only says "nothing here" ("N/A", "-", "n.d.", ...; `EMPTY_MARKERS`) becomes
None and is recorded as "empty_marker". A reference without any digit (the model once returned a
person's name as "Your reference") is dropped before anything else sees it.
"""

import re
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, model_validator

from steps.confirmations.normalize import DateKind

DocType = Literal[
    "order_confirmation",
    "delivery_note",
    "invoice",
    "quote",
    "innova_purchase_order",  # issued by Innova itself (its letterhead, "Ordine fornitore n°")
    "email",  # a printed email or email thread
    "other",
]

EVIDENCE_MAX = 160  # chars; cut in code too (`read.py`)

# A text field holding only one of these (trimmed, any case) is empty
EMPTY_MARKERS = frozenset({"n/a", "na", "n.a.", "-", "--", "—", "none", "null", "nd", "n.d."})
_DIGIT = re.compile(r"\d")


def is_empty_marker(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() in EMPTY_MARKERS


def has_digit(value: Any) -> bool:
    return isinstance(value, str) and _DIGIT.search(value) is not None


LINE_FIELDS = (
    "innova_order_ref",
    "innova_item",
    "supplier_item",
    "quantity_text",
    "unit_text",
    "unit_price_text",
    "discount_text",
    "line_amount_text",
    "date_text",
    "date_label",
    "date_kind",
    "requested_date_text",
    "evidence",
)
DOCUMENT_FIELDS = (
    "doc_type",
    "supplier_doc_number",
    "supplier_doc_date_text",
    "revision_text",
    "innova_order_refs",
    "currency_text",
    "lines",
)


def _coerce(
    data: Any, text_fields: tuple[str, ...], enums: dict[str, tuple[tuple[str, ...], str]]
) -> Any:
    """Numbers in text fields -> str; out-of-enum values -> the fallback. Records each change."""
    if not isinstance(data, dict):
        return data  # Pydantic reports the wrong type
    out = dict(data)
    coerced: dict[str, str] = {}
    for name in text_fields:
        value = out.get(name)
        if isinstance(value, int | float) and not isinstance(value, bool):
            out[name] = str(value)
            coerced[name] = "from_number"
        elif is_empty_marker(value):
            out[name] = None
            coerced[name] = "empty_marker"
    for name, (allowed, fallback) in enums.items():
        if name in out and out[name] not in allowed:
            out[name] = fallback
            coerced[name] = "out_of_enum"
    out["coerced"] = coerced
    return out


class RawLine(BaseModel):
    """One line of the document, as written. Extra keys from the model are dropped."""

    model_config = ConfigDict(extra="ignore")

    innova_order_ref: str | None = None
    innova_item: str | None = None
    supplier_item: str | None = None
    quantity_text: str | None = None
    unit_text: str | None = None
    unit_price_text: str | None = None
    discount_text: str | None = None
    line_amount_text: str | None = None
    date_text: str | None = None
    date_label: str | None = None
    date_kind: DateKind = "unknown"
    requested_date_text: str | None = None
    evidence: str | None = None
    coerced: dict[str, str] = {}

    @model_validator(mode="before")
    @classmethod
    def _tolerate(cls, data: Any) -> Any:
        text = tuple(f for f in LINE_FIELDS if f != "date_kind")
        out = _coerce(data, text, {"date_kind": (get_args(DateKind), "unknown")})
        ref = out.get("innova_order_ref") if isinstance(out, dict) else None
        if isinstance(ref, str) and not has_digit(ref):  # not a number: never kept
            out["innova_order_ref"] = None
        return out


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


class RawOrderRef(BaseModel):
    """One reference number of the header with the label written next to it."""

    model_config = ConfigDict(extra="ignore")

    text: str | None = None
    label: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _tolerate(cls, data: Any) -> Any:
        if isinstance(data, dict) and is_empty_marker(data.get("label")):
            return data | {"label": None}
        return data


class RawDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")

    doc_type: DocType = "other"
    supplier_doc_number: str | None = None
    supplier_doc_date_text: str | None = None
    revision_text: str | None = None
    innova_order_refs: list[RawOrderRef] = []
    currency_text: str | None = None
    lines: list[RawLine] = []
    coerced: dict[str, str] = {}

    @model_validator(mode="before")
    @classmethod
    def _tolerate(cls, data: Any) -> Any:
        text = ("supplier_doc_number", "supplier_doc_date_text", "revision_text", "currency_text")
        out = _coerce(data, text, {"doc_type": (get_args(DocType), "other")})
        if isinstance(out, dict) and isinstance(out.get("innova_order_refs"), list):
            refs, from_number = [], False
            for ref in out["innova_order_refs"]:
                if isinstance(ref, dict) and _is_number(ref.get("text")):
                    ref, from_number = ref | {"text": str(ref["text"])}, True
                elif _is_number(ref):  # conf-v2 shape, as a number
                    ref, from_number = {"text": str(ref), "label": None}, True
                elif isinstance(ref, str):  # conf-v2 shape
                    ref = {"text": ref, "label": None}
                if isinstance(ref, dict) and not has_digit(ref.get("text")):
                    continue  # no digit: not a reference number (maybe a name), dropped now
                refs.append(ref)
            out["innova_order_refs"] = refs
            if from_number:
                out["coerced"]["innova_order_refs"] = "from_number"
        return out


class RawReading(BaseModel):
    model_config = ConfigDict(extra="ignore")

    documents: list[RawDocument]


def _text(description: str) -> dict[str, Any]:
    return {"type": ["string", "null"], "description": description}


LINE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "innova_order_ref": _text("Innova order reference cited on this line, as written"),
        "innova_item": _text(
            "Innova item code as written: N + 6 digits + 1 letter, optionally followed by a "
            "3-digit suffix (e.g. N123456A or N123456A789), sometimes with 4 digits before the "
            "N, any case. Put it here even if it appears in the description or after a label "
            "like 'Vs. codice', 'Vs.Codice:', 'VS.COD.', 'Codice materiale del cliente', 'Your "
            "item'. A drawing number ('Disegno: ...', or a code ending in '-02') is not the item "
            "code: if the full code appears on the next line, use that."
        ),
        "supplier_item": _text("The supplier's own item code, as written (never the Innova code)"),
        "quantity_text": _text("Quantity, as written"),
        "unit_text": _text("Unit of measure, as written"),
        "unit_price_text": _text("Unit price, as written"),
        "discount_text": _text("Discount, as written"),
        "line_amount_text": _text("Line amount, as written"),
        "date_text": _text(
            "The supplier's confirmed date of this line, as written. If the line shows two "
            "dates (confirmed / requested), the confirmed one."
        ),
        "date_label": _text("The column header or label of the date, exactly as written"),
        "date_kind": {
            "type": "string",
            "enum": ["ship", "delivery", "unknown"],
            "description": "ship if the date is when goods leave the supplier (evasione, "
            "spedizione, dispatch, shipping, ritiro, pick up); delivery if it is when goods "
            "arrive at Innova "
            "(consegna, delivery, arrivo); otherwise unknown",
        },
        "requested_date_text": _text(
            "The date requested by Innova, as written, when the line shows it (e.g. the second "
            "date under a header like 'Dt.Cons / Conf. Rich.' or 'confirmed / requested')"
        ),
        "evidence": _text(f"The text of the line as it appears, at most {EVIDENCE_MAX} chars"),
    },
    "required": list(LINE_FIELDS),
    "additionalProperties": False,
}

ORDER_REF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "text": _text(
            "The reference NUMBER (it contains digits), as written, with its date if written "
            "with it. Never a name of a person, an email or a phone number."
        ),
        "label": _text(
            "The label written next to it, exactly as written (e.g. 'Vs. riferimento', "
            "'Vs. ordine', 'Your order', 'Offerta'); null if there is none"
        ),
    },
    "required": ["text", "label"],
    "additionalProperties": False,
}

DOCUMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "doc_type": {
            "type": "string",
            "enum": list(get_args(DocType)),
            "description": "innova_purchase_order if the document is issued by Innova itself "
            "(Innova's letterhead, 'Ordine fornitore n°'); email if it is a printed email or "
            "email thread; otherwise the kind of document the supplier issued",
        },
        "supplier_doc_number": _text("The supplier's document number, as written"),
        "supplier_doc_date_text": _text("The document date, as written"),
        "revision_text": _text("Revision or version of the document, as written"),
        "innova_order_refs": {
            "type": "array",
            "items": ORDER_REF_SCHEMA,
            "description": "EVERY reference number in the header with its label, including the "
            "supplier's own numbers (offer, document, customer code). Only numbers (they contain "
            "digits): never names of people, emails or phone numbers, even when labelled as a "
            "reference",
        },
        "currency_text": _text("Currency, as written"),
        "lines": {
            "type": "array",
            "items": LINE_SCHEMA,
            "description": "Only lines of a table of ordered items in a document issued by the "
            "supplier; never a line taken from a sentence written by Innova",
        },
    },
    "required": list(DOCUMENT_FIELDS),
    "additionalProperties": False,
}

READING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"documents": {"type": "array", "items": DOCUMENT_SCHEMA}},
    "required": ["documents"],
    "additionalProperties": False,
}
