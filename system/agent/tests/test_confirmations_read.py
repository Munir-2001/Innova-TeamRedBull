"""read_confirmation with the fake extractor on three synthetic layouts, plus the error paths.

All codes, order numbers, prices and dates are invented. The layouts reproduce, in shape only,
what the first real run showed: swapped item codes, date_kind left unknown, two dates on a line,
a date missing although the evidence shows it, numbers sent as JSON numbers.
"""

import json
import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from steps.confirmations.prompt import PROMPT_VERSION, SYSTEM
from steps.confirmations.read import ConfirmationReading, read_confirmation
from steps.confirmations.schema import (
    DOCUMENT_FIELDS,
    DOCUMENT_SCHEMA,
    LINE_FIELDS,
    LINE_SCHEMA,
    ORDER_REF_SCHEMA,
    READING_SCHEMA,
    RawDocument,
    RawLine,
    RawOrderRef,
)
from steps.shared.llm.haiku import HaikuError, HaikuTimeout
from steps.shared.llm.provider import FakePdfExtractor, PdfExtractionError

EMAIL_DATE = date(2025, 11, 20)
PDFS = [("supplier_conferma_8901.pdf", b"%PDF-1.4 a"), ("second.pdf", b"%PDF-1.4 b")]


def _line(**values: Any) -> dict[str, Any]:
    line: dict[str, Any] = dict.fromkeys(LINE_FIELDS)
    line["date_kind"] = "unknown"
    return line | values


def _doc(lines: list[dict[str, Any]], **values: Any) -> dict[str, Any]:
    doc: dict[str, Any] = dict.fromkeys(DOCUMENT_FIELDS)
    doc |= {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": lines}
    return doc | values


# A) Italian, 2 pages: order ref in the header only; columns "supplier code" and "Innova code with
#    suffix" that the model swapped (a); "Dt.Cons / Conf. Rich." with both dates (c) and the model's
#    date_kind left unknown (b); 4-decimal prices, empty discount; a line the supplier merged
#    (60 pieces); a line whose date is only in the evidence (d).
LAYOUT_A = {
    "documents": [
        _doc(
            [
                _line(
                    innova_item="4471230011XK02",
                    supplier_item="N999001A123",
                    quantity_text="1.000",
                    unit_text="PZ",
                    unit_price_text="7,9000",
                    line_amount_text="7.900,00",
                    date_text="24/11/2025",
                    date_label="Dt.Cons / Conf. Rich.",
                    requested_date_text="20/11/2025",
                    evidence="4471230011XK02 N999001A123 PZ 1.000 7,9000 7.900,00 24/11/2025",
                ),
                _line(
                    innova_item="N999002A",
                    supplier_item="4471230012XK02",
                    quantity_text="60",
                    unit_text="PZ",
                    unit_price_text="12,5000",
                    line_amount_text="750,00",
                    date_text="01/12/2025",
                    date_label="Dt.Cons / Conf. Rich.",
                    requested_date_text="28/11/2025",
                    evidence="x" * 400,
                ),
                _line(
                    supplier_item="4471230013XK02",
                    quantity_text="10",
                    unit_text="PZ",
                    date_label="Dt.Cons / Conf. Rich.",
                    evidence="4471230013XK02 GUARNIZIONE PZ 10 05/12/2025",
                ),
            ],
            supplier_doc_number="OC 2025/1187",
            supplier_doc_date_text="18/11/2025",
            innova_order_refs=["8901"],
            currency_text="EUR",
        )
    ]
}

# B) English: "4xx/C from dd.mm.yyyy", supplier code only, no unit; quantity and price sent as JSON
#    numbers; "Dispatch Date" with a date_kind outside the enum.
LAYOUT_B = {
    "documents": [
        _doc(
            [
                _line(
                    innova_order_ref="412/C from 03.11.2025",
                    supplier_item="SX-2041",
                    quantity_text=250,
                    unit_price_text=22.5,
                    line_amount_text="5,625.00",
                    date_text="12.12.2025",
                    date_label="Dispatch Date",
                    date_kind="dispatch",
                )
            ],
            supplier_doc_number="SO-77120",
            supplier_doc_date_text="10.11.2025",
            innova_order_refs=["412/C from 03.11.2025"],
            currency_text="EUR",
        )
    ]
}

# C) Italian: "Vs. riferimento 8xxx del dd/mm/yyyy" and an "O yyyy/nnnn" reference, "Vs. codice
#    N999..." under the description, "DataEvasPrev" (the model said delivery), discount "0,0",
#    a doc_type outside the enum.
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
                    date_kind="delivery",
                )
            ],
            doc_type="conferma d'ordine",
            supplier_doc_date_text="06/11/2025",
            innova_order_refs=["8955 del 05/11/2025", "O 2025/8956"],
        )
    ]
}


def _read(answer: dict[str, Any] | str) -> ConfirmationReading:
    raw = answer if isinstance(answer, str) else json.dumps(answer)
    return read_confirmation(PDFS, EMAIL_DATE, FakePdfExtractor(raw), 30)


def test_layout_a_italian_two_pages() -> None:
    reading = _read(LAYOUT_A)
    assert reading.status == "ok" and reading.prompt_version == PROMPT_VERSION == "conf-v5"
    assert reading.n_pdfs == 2 and reading.model == "fake" and reading.error_fields == []
    (doc,) = reading.documents
    assert doc.number_style == "it"
    (ref,) = doc.order_refs  # conf-v2 shape (a plain string): label None
    assert (ref.number, ref.series, ref.order_date, ref.year) == ("8901", "", None, None)
    assert ref.label is None and (doc.order_ref, doc.order_ref_source) == (ref, "only_one")
    assert doc.doc_date.value == date(2025, 11, 18)
    first, merged, no_date = doc.lines
    # a) swapped codes are put back
    assert (first.innova_item, first.supplier_item) == ("N999001A123", "4471230011XK02")
    assert first.item_fix == "swapped"
    assert merged.item_fix is None and merged.innova_item == "N999002A"
    # b) the label decides the kind
    assert (first.date_kind, first.date_kind_source) == ("delivery", "label")
    # c) confirmed and requested date both kept
    assert (first.date.value, first.date.flag) == (date(2025, 11, 24), "ok")
    assert first.requested_date.value == date(2025, 11, 20)
    assert first.order_ref is None  # the order is only in the header
    assert first.quantity.value == Decimal("1000")  # "1.000" settled by the document's style
    assert (first.unit_text, first.unit) == ("PZ", "NR")
    assert first.unit_price.value == Decimal("7.9000")
    assert first.discount.flag == "missing" and first.discount.value is None
    assert first.line_amount.value == Decimal("7900.00")
    assert merged.quantity.value == Decimal("60")
    assert merged.evidence is not None and len(merged.evidence) == 160
    # d) a date in the evidence only: flagged, not filled
    assert (no_date.date.value, no_date.date.flag) == (None, "missing_but_in_evidence")
    assert no_date.requested_date.flag == "missing"
    assert no_date.item_fix == "no_innova_code"


def test_layout_b_english() -> None:
    reading = _read(LAYOUT_B)
    assert reading.status == "ok"
    (doc,) = reading.documents
    assert doc.number_style == "en"  # from "5,625.00" only: JSON numbers do not vote
    (ref,) = doc.order_refs
    assert (ref.number, ref.series, ref.order_date) == ("412", "C", date(2025, 11, 3))
    (line,) = doc.lines
    assert line.order_ref is not None and line.order_ref.number == "412"
    assert (line.innova_item, line.supplier_item, line.item_fix) == (
        None,
        "SX-2041",
        "no_innova_code",
    )
    assert (line.quantity.text, line.quantity.value, line.quantity.flag) == (
        "250",
        Decimal("250"),
        "from_number",
    )
    assert (line.unit_price.value, line.unit_price.flag) == (Decimal("22.5"), "from_number")
    assert line.unit is None
    assert line.line_amount.value == Decimal("5625.00")
    assert (line.date.value, line.date_kind, line.date_kind_source) == (
        date(2025, 12, 12),
        "ship",
        "label",
    )
    assert line.coerced == {
        "quantity_text": "from_number",
        "unit_price_text": "from_number",
        "date_kind": "out_of_enum",
    }


def test_layout_c_italian_vs_riferimento() -> None:
    reading = _read(LAYOUT_C)
    (doc,) = reading.documents
    assert doc.doc_type == "other" and doc.coerced == {"doc_type": "out_of_enum"}
    first, second = doc.order_refs
    assert (first.number, first.order_date, first.year) == ("8955", date(2025, 11, 5), None)
    assert (second.number, second.series, second.year) == ("8956", "", 2025)
    assert (doc.order_ref, doc.order_ref_source) == (None, "ambiguous")  # two, no labels
    (line,) = doc.lines
    assert line.innova_item == "N999003A" and line.item_fix is None
    assert line.quantity.value == Decimal("100.00") and line.unit == "NR"
    assert line.discount.value == Decimal("0.0") and line.discount.flag == "ok"
    assert line.date.value == date(2025, 12, 2)
    assert (line.date_kind, line.date_kind_source) == ("ship", "label")  # label beats the model


@pytest.mark.parametrize(
    ("label", "model_kind", "kind", "source"),
    [
        ("Data spedizione / consegna", "delivery", "delivery", "model"),  # label names both
        ("Data", "ship", "ship", "model"),
        (None, "unknown", "unknown", "model"),
        ("Dt.Cons.", "ship", "delivery", "label"),
    ],
)
def test_date_kind_falls_back_to_the_model(
    label: str | None, model_kind: str, kind: str, source: str
) -> None:
    answer = {"documents": [_doc([_line(date_label=label, date_kind=model_kind)])]}
    (line,) = _read(answer).documents[0].lines
    assert (line.date_kind, line.date_kind_source) == (kind, source)


@pytest.mark.parametrize(
    ("innova", "supplier", "expected"),
    [
        ("N999001A", "AB-77", ("N999001A", "AB-77", None)),
        ("AB-77", "N999001A", ("N999001A", "AB-77", "swapped")),
        ("4471230011XK02", "N999001A123", ("N999001A123", "4471230011XK02", "swapped")),
        ("1234N999001A123", "X9", ("1234N999001A123", "X9", None)),
        (None, "N999001A", ("N999001A", None, "swapped")),
        ("N999001A", "N999002A", ("N999001A", "N999002A", None)),  # both look Innova: kept
        ("AB-77", "CD-88", ("AB-77", "CD-88", "no_innova_code")),
        # the supplier's code copied into both fields: no Innova code
        ("XQ-5521", "XQ-5521", (None, "XQ-5521", "no_innova_code")),
        (" xq-5521 ", "XQ-5521", (None, "XQ-5521", "no_innova_code")),
        ("XQ5521", None, ("XQ5521", None, "no_innova_code")),
        (None, None, (None, None, "no_innova_code")),
    ],
)
def test_item_codes(
    innova: str | None, supplier: str | None, expected: tuple[Any, Any, Any]
) -> None:
    answer = {"documents": [_doc([_line(innova_item=innova, supplier_item=supplier)])]}
    (line,) = _read(answer).documents[0].lines
    assert (line.innova_item, line.supplier_item, line.item_fix) == expected


def test_ambiguous_number_without_document_style_is_flagged() -> None:
    answer = {"documents": [_doc([_line(quantity_text="1.000", unit_price_text="2.500")])]}
    (line,) = _read(answer).documents[0].lines
    assert (line.quantity.value, line.quantity.flag) == (None, "ambiguous")
    assert line.quantity.text == "1.000"


def test_json_number_in_an_italian_document_keeps_its_dot_decimal() -> None:
    answer = {"documents": [_doc([_line(quantity_text="1.000", unit_price_text=1.234)])]}
    answer["documents"][0]["lines"].append(_line(line_amount_text="7,90"))
    first, _ = _read(answer).documents[0].lines
    assert first.quantity.value == Decimal("1000")  # document style: it
    assert (first.unit_price.value, first.unit_price.flag) == (Decimal("1.234"), "from_number")


@pytest.mark.parametrize(
    ("line", "doc", "check"),
    [
        ({"discount_text": 0}, {}, lambda r: r.documents[0].lines[0].discount.flag),
        ({"line_amount_text": 750}, {}, lambda r: r.documents[0].lines[0].line_amount.flag),
        ({"date_text": 20251124}, {}, lambda r: r.documents[0].lines[0].date.flag),
        ({"innova_item": 999001}, {}, lambda r: r.documents[0].lines[0].innova_item),
        ({}, {"supplier_doc_number": 1187}, lambda r: r.documents[0].supplier_doc_number),
        ({}, {"innova_order_refs": [8036]}, lambda r: r.documents[0].order_refs[0].number),
        ({"date_kind": 5}, {}, lambda r: r.documents[0].lines[0].date_kind),
        ({}, {"doc_type": None}, lambda r: r.documents[0].doc_type),
    ],
)
def test_type_tolerance(line: dict[str, Any], doc: dict[str, Any], check: Any) -> None:
    reading = _read({"documents": [_doc([_line(**line)], **doc)]})
    assert reading.status == "ok"
    expected = {
        "discount_text": "from_number",
        "line_amount_text": "from_number",
        "date_text": "unparsed",  # a number is not a date: converted to text, then not read
        "innova_item": "999001",
        "supplier_doc_number": "1187",
        "innova_order_refs": "8036",
        "date_kind": "unknown",
        "doc_type": "other",
    }[next(iter(line or doc))]
    assert check(reading) == expected


def test_extra_keys_from_the_model_are_dropped() -> None:
    answer = {"documents": [_doc([_line(quantity_text="5", contact="someone")], signer="x")]}
    reading = _read(answer)
    assert reading.status == "ok"
    assert "someone" not in reading.model_dump_json() and "signer" not in reading.model_dump_json()


@pytest.mark.parametrize(
    ("answer", "status", "fields"),
    [
        ("not json {", "invalid_json", []),
        ("", "invalid_json", []),
        ({"documents": "x"}, "schema_error", ["documents: list_type"]),
        ({"pages": 2}, "schema_error", ["documents: missing"]),
        ({"documents": ["x"]}, "schema_error", ["documents.0: model_type"]),
        ({"documents": [{"lines": {"a": 1}}]}, "schema_error", ["documents.0.lines: list_type"]),
        (
            {"documents": [{"lines": [{"quantity_text": ["SECRET-60"], "evidence": True}]}]},
            "schema_error",
            [
                "documents.0.lines.0.quantity_text: string_type",
                "documents.0.lines.0.evidence: string_type",
            ],
        ),
        (
            {"documents": [{"innova_order_refs": "SECRET-8036"}]},
            "schema_error",
            ["documents.0.innova_order_refs: list_type"],
        ),
    ],
)
def test_bad_answers_become_a_status(
    answer: dict[str, Any] | str, status: str, fields: list[str]
) -> None:
    reading = _read(answer)
    assert (reading.status, reading.error_fields, reading.documents) == (status, fields, [])
    assert "SECRET" not in reading.model_dump_json()  # paths and error types, never values


def test_empty_documents_is_ok_with_nothing_found() -> None:
    reading = _read({"documents": []})
    assert reading.status == "ok" and reading.documents == []


class _Raising:
    model = "raising"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def extract_json_pdfs(self, *args: Any) -> str:
        raise self.exc


def test_extractor_errors_keep_only_the_type() -> None:
    reading = read_confirmation(PDFS, EMAIL_DATE, _Raising(PdfExtractionError("secret detail")), 30)
    assert (reading.status, reading.error_type) == (
        "extractor_error",
        "PdfExtractionError:no_tool_use",
    )
    assert "secret" not in reading.model_dump_json()


@pytest.mark.parametrize(
    ("exc", "error_type"),
    [
        (HaikuError("refusal"), "HaikuError:refusal"),
        (HaikuError("max_tokens"), "HaikuError:max_tokens"),
        (HaikuError("no_tool_use"), "HaikuError:no_tool_use"),
        (HaikuTimeout("timeout"), "HaikuTimeout:timeout"),
        (HaikuError("api:RateLimitError:429"), "HaikuError:api:RateLimitError:429"),
        (PdfExtractionError("secret detail"), "PdfExtractionError:no_tool_use"),
    ],
)
def test_haiku_error_becomes_extractor_error(exc: Exception, error_type: str) -> None:
    """The reason stays next to the class, so a refusal, a cut answer and a 429 differ."""
    reading = read_confirmation(PDFS, EMAIL_DATE, _Raising(exc), 30)
    assert (reading.status, reading.error_type) == ("extractor_error", error_type)
    assert reading.documents == [] and reading.tokens is None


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


def test_prompt_v4_rules() -> None:
    for rule in ("N + 6 digits + 1 letter", "date_kind: ship", "requested_date_text", "null only"):
        assert rule in SYSTEM
    assert "Report EVERY reference number in the header with its label" in SYSTEM
    assert "do not choose, report them all" in SYSTEM
    assert "Report only reference NUMBERS (they contain digits)" in SYSTEM
    assert "Never report names of people, emails or phone numbers" in SYSTEM
    described = json.dumps(DOCUMENT_SCHEMA["properties"]["innova_order_refs"])
    assert "never names of people" in described and "Never a name of a person" in described
    described = json.dumps(LINE_SCHEMA)
    assert "3-digit suffix" in described and "confirmed / requested" in described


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
    assert "evidence" in keys and "innova_item" in keys and "coerced" not in keys
    assert not [k for k in keys if PERSONAL.search(k)]


def test_schema_matches_the_models() -> None:
    assert set(LINE_SCHEMA["properties"]) == set(LINE_FIELDS) == set(LINE_SCHEMA["required"])
    assert set(RawLine.model_fields) == {*LINE_FIELDS, "coerced"}
    assert set(DOCUMENT_SCHEMA["properties"]) == set(DOCUMENT_FIELDS)
    assert set(RawDocument.model_fields) == {*DOCUMENT_FIELDS, "coerced"}
    refs = DOCUMENT_SCHEMA["properties"]["innova_order_refs"]["items"]
    assert refs is ORDER_REF_SCHEMA and set(refs["required"]) == {"text", "label"}
    assert set(RawOrderRef.model_fields) == {"text", "label"}


# D) conf-v3: the header holds several references with their labels; the supplier's own code
#    ("letters + digits") next to Innova's order. The code chooses by label.
LAYOUT_D = {
    "documents": [
        _doc(
            [_line(supplier_item="KV-3310", innova_item="KV-3310", quantity_text="40")],
            innova_order_refs=[
                {"text": "KVR418273", "label": "Codice cliente"},
                {"text": "OF 2025/0912", "label": "Offerta"},
                {"text": "7342 del 03/11/2025", "label": "Vs. riferimento"},
            ],
        )
    ]
}


def test_layout_d_reference_chosen_by_label() -> None:
    (doc,) = _read(LAYOUT_D).documents
    code, offer, ours = doc.order_refs
    assert (code.label, code.number, code.flag) == ("Codice cliente", None, "unparsed")
    assert (offer.label, offer.number, offer.year) == ("Offerta", "0912", 2025)
    assert doc.order_ref == ours and doc.order_ref_source == "label"
    assert (ours.number, ours.order_date) == ("7342", date(2025, 11, 3))
    (line,) = doc.lines
    assert (line.innova_item, line.supplier_item, line.item_fix) == (
        None,
        "KV-3310",
        "no_innova_code",
    )


def _ref(text: Any, label: str | None = None) -> dict[str, Any]:
    return {"text": text, "label": label}


@pytest.mark.parametrize(
    ("refs", "number", "source"),
    [
        ([], None, "none"),
        (["7342"], "7342", "only_one"),  # conf-v2 shape
        ([_ref("7342")], "7342", "only_one"),
        ([_ref("7342", "Vs. riferimento")], "7342", "label"),
        ([_ref("7342", "Vs. Ordine N.")], "7342", "label"),
        ([_ref("7342", "Your order"), _ref("5521", "Our ref.")], "7342", "label"),
        ([_ref("7342", "Riferimenti"), _ref("2025/0912", "Offerta")], "7342", "label"),
        ([_ref("7342", "PO"), _ref("6610", "Documento")], "7342", "label"),
        ([_ref("2025/7342", "Order No."), _ref("7342", "Your ref.")], "7342", "label"),  # same
        ([_ref("7342", "Vs. rif."), _ref("7343", "Vs. ordine")], None, "ambiguous"),
        ([_ref("7342"), _ref("6610")], None, "ambiguous"),
        ([_ref("7342"), _ref("6610", "Ns. conferma")], "7342", "only_one"),  # supplier dropped
        ([_ref("6610", "Offerta"), _ref("5521", "Preventivo")], None, "none"),
        ([_ref("KVR418273", "Vs. riferimento")], None, "none"),  # unreadable: not chosen
        ([_ref("KVR418273"), _ref("7342")], "7342", "only_one"),
        ([_ref("7342", "Commessa")], None, "ambiguous"),  # unknown label: to check
        ([_ref("7342", "Posizione")], None, "ambiguous"),  # "po" is a whole word only
        ([_ref("7342", "Vs. ordine / Ns. offerta")], None, "ambiguous"),  # both kinds: says nothing
        ([_ref(None, "Vs. ordine"), _ref("  "), _ref("7342")], "7342", "only_one"),  # empty skipped
        ([_ref(7342, "Your order")], "7342", "label"),  # JSON number
    ],
)
def test_order_ref_choice(refs: list[Any], number: str | None, source: str) -> None:
    (doc,) = _read({"documents": [_doc([], innova_order_refs=refs)]}).documents
    chosen = doc.order_ref.number if doc.order_ref else None
    assert (chosen, doc.order_ref_source) == (number, source)


def test_order_ref_number_in_the_new_shape_is_recorded() -> None:
    (doc,) = _read({"documents": [_doc([], innova_order_refs=[_ref(7342, "PO")])]}).documents
    assert doc.coerced == {"innova_order_refs": "from_number"}
    assert (doc.order_refs[0].text, doc.order_refs[0].label) == ("7342", "PO")


@pytest.mark.parametrize(
    "marker", ["N/A", " n/a ", "NA", "n.a.", "-", "--", "—", "None", "NULL", "nd", "N.D."]
)
def test_empty_markers_become_none(marker: str) -> None:
    line = _line(
        innova_item=marker, supplier_item="QW-118", discount_text=marker, date_label=marker
    )
    doc = _doc([line], supplier_doc_number=marker, revision_text=marker, currency_text=marker)
    doc["innova_order_refs"] = [_ref("7342", marker)]
    (out,) = _read({"documents": [doc]}).documents
    (got,) = out.lines
    assert (got.innova_item, got.supplier_item, got.item_fix) == (None, "QW-118", "no_innova_code")
    assert (got.discount.text, got.discount.flag, got.date_label) == (None, "missing", None)
    assert got.coerced == {
        "innova_item": "empty_marker",
        "discount_text": "empty_marker",
        "date_label": "empty_marker",
    }
    assert (out.supplier_doc_number, out.revision_text, out.currency_text) == (None, None, None)
    assert out.coerced["supplier_doc_number"] == "empty_marker"
    assert out.order_refs[0].label is None and out.order_ref_source == "only_one"


@pytest.mark.parametrize("text", ["N/Ax", "-5", "NAD", "0", "n.d.r."])
def test_values_that_only_look_like_markers_are_kept(text: str) -> None:
    (doc,) = _read({"documents": [_doc([_line(supplier_item=text)])]}).documents
    assert doc.lines[0].supplier_item == text


def test_a_reference_without_digits_is_dropped_everywhere() -> None:
    name = "Ottavia Brenzoni-Marlet"  # invented
    refs = [_ref(name, "Your reference"), _ref("7342", "Your order"), "Lindqvist"]
    line = _line(innova_order_ref=name, supplier_item="QW-118")
    reading = _read({"documents": [_doc([line], innova_order_refs=refs)]})
    (doc,) = reading.documents
    assert [r.text for r in doc.order_refs] == ["7342"]
    assert doc.order_ref is not None and doc.order_ref_source == "label"
    assert doc.lines[0].order_ref is None
    dumped = reading.model_dump_json()
    assert "Ottavia" not in dumped and "Brenzoni" not in dumped and "Lindqvist" not in dumped


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        ("EUR", "EUR"),
        (" eur ", "eur"),
        ("EURO", "EURO"),
        ("€", "€"),
        ("CHF", "CHF"),
        ("USD", "USD"),
        ("$", "$"),
        ("£", "£"),
        ("Valuta (vuota; nessun simbolo)", None),
        ("EUR 1", None),
        ("EURUSD", None),
        ("E U R", None),
        ("", None),
        (None, None),
    ],
)
def test_currency_kept_only_when_it_looks_like_one(text: str | None, currency: str | None) -> None:
    (doc,) = _read({"documents": [_doc([], currency_text=text)]}).documents
    assert doc.currency_text == currency
