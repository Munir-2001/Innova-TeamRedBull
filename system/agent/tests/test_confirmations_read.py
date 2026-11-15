"""read_confirmation with the fake extractor on three synthetic layouts, plus the error paths.

All codes, order numbers, prices and dates are invented.
"""

import json
import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from steps.confirmations.prompt import PROMPT_VERSION, SYSTEM
from steps.confirmations.read import ConfirmationReading, read_confirmation
from steps.confirmations.schema import (
    DOCUMENT_SCHEMA,
    LINE_SCHEMA,
    READING_SCHEMA,
    RawDocument,
    RawLine,
)
from steps.shared.llm.anthropic import FakePdfExtractor, PdfExtractionError

EMAIL_DATE = date(2025, 11, 20)
PDFS = [("supplier_conferma_8901.pdf", b"%PDF-1.4 a"), ("second.pdf", b"%PDF-1.4 b")]


def _line(**values: Any) -> dict[str, Any]:
    line: dict[str, Any] = dict.fromkeys(RawLine.model_fields)
    line["date_kind"] = "unknown"
    return line | values


def _doc(lines: list[dict[str, Any]], **values: Any) -> dict[str, Any]:
    doc: dict[str, Any] = dict.fromkeys(RawDocument.model_fields)
    doc |= {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": lines}
    return doc | values


# A) Italian, 2 pages: order ref in the header only, Innova code with suffix in the description,
#    4-decimal prices, empty discount, "Dt.Cons / Conf. Rich." with confirmed and requested date,
#    one line the supplier merged (60 pieces on one line).
LAYOUT_A = {
    "documents": [
        _doc(
            [
                _line(
                    innova_item="N999001A123",
                    supplier_item="VT-0042",
                    quantity_text="1.000",
                    unit_text="PZ",
                    unit_price_text="7,9000",
                    line_amount_text="7.900,00",
                    date_text="24/11/2025",
                    date_label="Dt.Cons / Conf. Rich.",
                    date_kind="delivery",
                    requested_date_text="20/11/2025",
                    evidence="VT-0042 VALVOLA N999001A123 PZ 1.000 7,9000 7.900,00 24/11/2025",
                ),
                _line(
                    innova_item="N999002A",
                    supplier_item="VT-0043",
                    quantity_text="60",
                    unit_text="PZ",
                    unit_price_text="12,5000",
                    line_amount_text="750,00",
                    date_text="01/12/2025",
                    date_label="Dt.Cons / Conf. Rich.",
                    date_kind="delivery",
                    requested_date_text="28/11/2025",
                    evidence="x" * 400,
                ),
            ],
            supplier_doc_number="OC 2025/1187",
            supplier_doc_date_text="18/11/2025",
            innova_order_refs=["8901"],
            currency_text="EUR",
        )
    ]
}

# B) English: "4xx/C from dd.mm.yyyy", supplier code only, no unit, "22.50", Dispatch Date = ship.
LAYOUT_B = {
    "documents": [
        _doc(
            [
                _line(
                    innova_order_ref="412/C from 03.11.2025",
                    supplier_item="SX-2041",
                    quantity_text="250",
                    unit_price_text="22.50",
                    line_amount_text="5,625.00",
                    date_text="12.12.2025",
                    date_label="Dispatch Date",
                    date_kind="ship",
                )
            ],
            supplier_doc_number="SO-77120",
            supplier_doc_date_text="10.11.2025",
            innova_order_refs=["412/C from 03.11.2025"],
            currency_text="EUR",
        )
    ]
}

# C) Italian: "Vs. riferimento 8xxx del dd/mm/yyyy", "Vs. codice N999..." under the description,
#    "DataEvasPrev" = ship, discount "0,0".
LAYOUT_C = {
    "documents": [
        _doc(
            [
                _line(
                    innova_item="N999003A",
                    supplier_item="MC 55/3",
                    quantity_text="100,00",
                    unit_text="NR",
                    unit_price_text="3,25",
                    discount_text="0,0",
                    line_amount_text="325,00",
                    date_text="02-12-25",
                    date_label="DataEvasPrev",
                    date_kind="ship",
                )
            ],
            supplier_doc_date_text="06/11/2025",
            innova_order_refs=["8955 del 05/11/2025"],
        )
    ]
}


def _read(answer: dict[str, Any] | str) -> ConfirmationReading:
    raw = answer if isinstance(answer, str) else json.dumps(answer)
    return read_confirmation(PDFS, EMAIL_DATE, FakePdfExtractor(raw), 30)


def test_layout_a_italian_two_pages() -> None:
    reading = _read(LAYOUT_A)
    assert reading.status == "ok" and reading.prompt_version == PROMPT_VERSION == "conf-v1"
    assert reading.n_pdfs == 2 and reading.model == "fake"
    (doc,) = reading.documents
    assert doc.number_style == "it"
    (ref,) = doc.order_refs
    assert (ref.number, ref.series, ref.order_date, ref.flag) == ("8901", "", None, "ok")
    assert doc.doc_date.value == date(2025, 11, 18)
    first, merged = doc.lines
    assert first.order_ref is None  # the order is only in the header
    assert first.innova_item == "N999001A123"
    assert first.quantity.value == Decimal("1000")  # "1.000" settled by the document's style
    assert first.quantity.flag == "ok" and first.quantity.text == "1.000"
    assert (first.unit_text, first.unit) == ("PZ", "NR")
    assert first.unit_price.value == Decimal("7.9000")
    assert first.discount.flag == "missing" and first.discount.value is None
    assert first.line_amount.value == Decimal("7900.00")
    assert (first.date.value, first.date_kind) == (date(2025, 11, 24), "delivery")
    assert first.requested_date.value == date(2025, 11, 20)
    assert first.date_label == "Dt.Cons / Conf. Rich."
    assert merged.quantity.value == Decimal("60")
    assert merged.evidence is not None and len(merged.evidence) == 300


def test_layout_b_english() -> None:
    reading = _read(LAYOUT_B)
    (doc,) = reading.documents
    assert doc.number_style == "en"
    (ref,) = doc.order_refs
    assert (ref.number, ref.series, ref.order_date) == ("412", "C", date(2025, 11, 3))
    (line,) = doc.lines
    assert line.order_ref is not None and line.order_ref.number == "412"
    assert line.innova_item is None and line.supplier_item == "SX-2041"
    assert line.quantity.value == Decimal("250")
    assert line.unit is None and line.unit_text is None
    assert line.unit_price.value == Decimal("22.50")
    assert line.line_amount.value == Decimal("5625.00")
    assert (line.date.value, line.date_kind, line.date_label) == (
        date(2025, 12, 12),
        "ship",
        "Dispatch Date",
    )


def test_layout_c_italian_vs_riferimento() -> None:
    reading = _read(LAYOUT_C)
    (doc,) = reading.documents
    (ref,) = doc.order_refs
    assert (ref.number, ref.series, ref.order_date) == ("8955", "", date(2025, 11, 5))
    assert doc.supplier_doc_number is None and doc.currency_text is None
    (line,) = doc.lines
    assert line.innova_item == "N999003A"
    assert line.quantity.value == Decimal("100.00") and line.unit == "NR"
    assert line.discount.value == Decimal("0.0") and line.discount.flag == "ok"
    assert (line.date.value, line.date_kind) == (date(2025, 12, 2), "ship")


def test_ambiguous_number_without_document_style_is_flagged() -> None:
    answer = {"documents": [_doc([_line(quantity_text="1.000", unit_price_text="2.500")])]}
    (line,) = _read(answer).documents[0].lines
    assert (line.quantity.value, line.quantity.flag) == (None, "ambiguous")
    assert line.quantity.text == "1.000"


def test_extra_keys_from_the_model_are_dropped() -> None:
    answer = {"documents": [_doc([_line(quantity_text="5", contact="someone")], signer="x")]}
    reading = _read(answer)
    assert reading.status == "ok"
    assert "someone" not in reading.model_dump_json() and "signer" not in reading.model_dump_json()


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ("not json {", "invalid_json"),
        ("", "invalid_json"),
        ({"documents": "x"}, "schema_error"),
        ({"pages": 2}, "schema_error"),
        ({"documents": [{"doc_type": "letter"}]}, "schema_error"),
        ({"documents": [{"lines": [{"date_kind": "maybe"}]}]}, "schema_error"),
    ],
)
def test_bad_answers_become_a_status(answer: dict[str, Any] | str, status: str) -> None:
    reading = _read(answer)
    assert reading.status == status and reading.documents == []


def test_empty_documents_is_ok_with_nothing_found() -> None:
    reading = _read({"documents": []})
    assert reading.status == "ok" and reading.documents == []
    assert _read(json.dumps({"documents": []})).status == "ok"


class _Raising:
    model = "raising"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def extract_json_pdfs(self, *args: Any) -> str:
        raise self.exc


@pytest.mark.parametrize(
    ("exc", "name"),
    [
        (PdfExtractionError("secret detail"), "PdfExtractionError"),
        (httpx.ReadTimeout("secret detail"), "ReadTimeout"),
        (
            httpx.HTTPStatusError(
                "secret detail",
                request=httpx.Request("POST", "https://x.test"),
                response=httpx.Response(500),
            ),
            "HTTPStatusError",
        ),
    ],
)
def test_extractor_errors_keep_only_the_type(exc: Exception, name: str) -> None:
    reading = read_confirmation(PDFS, EMAIL_DATE, _Raising(exc), 30)
    assert (reading.status, reading.error_type) == ("extractor_error", name)
    assert "secret" not in reading.model_dump_json()


def test_other_exceptions_are_not_swallowed() -> None:
    with pytest.raises(KeyError):
        read_confirmation(PDFS, EMAIL_DATE, _Raising(KeyError("bug")), 30)


def test_no_pdf_does_not_call_the_extractor() -> None:
    reading = read_confirmation([], EMAIL_DATE, _Raising(AssertionError("called")), 30)
    assert (reading.status, reading.n_pdfs, reading.documents) == ("no_pdf", 0, [])


class _Recording:
    model = "recording"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.last_tokens = (321, 45)

    def extract_json_pdfs(
        self,
        system: str,
        user: str,
        pdfs: Sequence[tuple[str, bytes]],
        schema: dict[str, Any],
        timeout_s: float,
    ) -> str:
        self.calls.append(
            {"system": system, "user": user, "pdfs": list(pdfs), "schema": schema, "t": timeout_s}
        )
        return json.dumps(LAYOUT_C)


def test_request_sends_neutral_names_and_only_the_email_date() -> None:
    extractor = _Recording()
    reading = read_confirmation(PDFS, EMAIL_DATE, extractor, 12.5)
    (call,) = extractor.calls
    assert call["system"] == SYSTEM and call["schema"] is READING_SCHEMA and call["t"] == 12.5
    assert call["pdfs"] == [
        ("attachment-1.pdf", b"%PDF-1.4 a"),
        ("attachment-2.pdf", b"%PDF-1.4 b"),
    ]
    assert "2025-11-20" in call["user"] and "supplier" not in call["user"]
    assert reading.tokens == (321, 45) and reading.model == "recording"


PERSONAL = re.compile(r"name|mail|phone|tel|fax|sign|contact|person|address|iban", re.I)


def _keys(schema: Any) -> set[str]:
    if isinstance(schema, dict):
        own = set(schema.get("properties", {}))
        return own | {k for v in schema.values() for k in _keys(v)}
    if isinstance(schema, list):
        return {k for v in schema for k in _keys(v)}
    return set()


def test_schema_has_no_personal_fields() -> None:
    keys = _keys(READING_SCHEMA)
    assert "evidence" in keys and "innova_item" in keys
    assert not [k for k in keys if PERSONAL.search(k)]


def test_schema_matches_the_models() -> None:
    assert (
        set(LINE_SCHEMA["properties"]) == set(RawLine.model_fields) == set(LINE_SCHEMA["required"])
    )
    assert set(DOCUMENT_SCHEMA["properties"]) == set(RawDocument.model_fields)
