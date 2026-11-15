"""What Haiku returns for a confirmation PDF: Pydantic models and the forced tool's JSON schema.

Every value is text, copied as written in the document; `normalize.py` converts it in code.
No field holds names, emails, phone numbers or signatures.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

DocType = Literal["order_confirmation", "delivery_note", "invoice", "quote", "other"]
DateKind = Literal["ship", "delivery", "unknown"]

EVIDENCE_MAX = 300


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


class RawDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")

    doc_type: DocType = "other"
    supplier_doc_number: str | None = None
    supplier_doc_date_text: str | None = None
    revision_text: str | None = None
    innova_order_refs: list[str] = []
    currency_text: str | None = None
    lines: list[RawLine] = []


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
            "Innova item code as written, with any suffix; may be in the description or in "
            "'Vs. codice' / 'your code'"
        ),
        "supplier_item": _text("The supplier's own item code, as written"),
        "quantity_text": _text("Quantity, as written"),
        "unit_text": _text("Unit of measure, as written"),
        "unit_price_text": _text("Unit price, as written"),
        "discount_text": _text("Discount, as written"),
        "line_amount_text": _text("Line amount, as written"),
        "date_text": _text("The confirmed date of this line, as written"),
        "date_label": _text("Column header or label of that date, as written"),
        "date_kind": {
            "type": "string",
            "enum": ["ship", "delivery", "unknown"],
            "description": "ship = shipping / dispatch / evasione; delivery = delivery / arrival "
            "/ consegna; unknown when in doubt",
        },
        "requested_date_text": _text("The date Innova requested, only if the document shows it"),
        "evidence": _text(f"The text of the line as it appears, at most {EVIDENCE_MAX} chars"),
    },
    "required": list(RawLine.model_fields),
    "additionalProperties": False,
}

DOCUMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "doc_type": {
            "type": "string",
            "enum": ["order_confirmation", "delivery_note", "invoice", "quote", "other"],
        },
        "supplier_doc_number": _text("The supplier's document number, as written"),
        "supplier_doc_date_text": _text("The document date, as written"),
        "revision_text": _text("Revision or version of the document, as written"),
        "innova_order_refs": {
            "type": "array",
            "items": {"type": "string"},
            "description": "References to Innova's purchase orders, as written",
        },
        "currency_text": _text("Currency, as written"),
        "lines": {"type": "array", "items": LINE_SCHEMA},
    },
    "required": list(RawDocument.model_fields),
    "additionalProperties": False,
}

READING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"documents": {"type": "array", "items": DOCUMENT_SCHEMA}},
    "required": ["documents"],
    "additionalProperties": False,
}
