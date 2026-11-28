"""Step 2f: every value read must be written in the PDF text; standing-order labels are dropped;
a PDF without text makes the document not usable. Since 28 Nov a number or date that is not
written is flagged and not used (the document is still compared); see also
`test_confirmations_grounding.py`.

All codes, numbers and texts are invented (same shape as the cases seen, never copied).
"""

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from steps.confirmations.normalize import codes_with_base, ref_label_kind
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationLine,
    pdf_text,
    read_confirmation,
)
from steps.confirmations.schema import DOCUMENT_FIELDS, LINE_FIELDS
from steps.s01_email_in.attachments import read_pdf
from steps.shared.llm.provider import FakePdfExtractor
from tests.nightly_helpers import make_pdf

EMAIL_DATE = date(2025, 11, 20)
PDFS = [("conf.pdf", b"%PDF-1.4 synthetic")]

# The PDF text of one confirmation: the code base, its drawing number, one full line
TEXT = (
    "CONFERMA D'ORDINE  Vs. ordine 7342 del 03/11/2025\n"
    "Pos  Codice  Vs. codice  Q.ta  UM  Prezzo  Sconto  Importo  Consegna\n"
    "1  VT-0042  N765432B  Disegno N765432B-01\n"
    "   PZ  120  3,2500  10,0  351,00  24/11/2025  (richiesta 20/11/2025)\n"
)


def _line(**values: Any) -> dict[str, Any]:
    line: dict[str, Any] = dict.fromkeys(LINE_FIELDS)
    line["date_kind"] = "unknown"
    return line | values


GOOD = {
    "innova_item": "N765432B",
    "supplier_item": "VT-0042",
    "quantity_text": "120",
    "unit_text": "PZ",
    "unit_price_text": "3,2500",
    "discount_text": "10,0",
    "line_amount_text": "351,00",
    "date_text": "24/11/2025",
    "requested_date_text": "20/11/2025",
    "evidence": "1 VT-0042 N765432B Disegno N765432B-01 PZ 120 3,2500 10,0 351,00 24/11/2025",
}


def _doc(lines: list[dict[str, Any]], **values: Any) -> dict[str, Any]:
    doc: dict[str, Any] = dict.fromkeys(DOCUMENT_FIELDS)
    doc |= {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": lines}
    return doc | values


def _read_doc(text: str | None = TEXT, **line: Any) -> ConfirmationDocument:
    answer = json.dumps({"documents": [_doc([_line(**(GOOD | line))])]})
    reading = read_confirmation(
        PDFS, EMAIL_DATE, FakePdfExtractor(answer), 30, text_of=lambda _: text
    )
    (doc,) = reading.documents
    return doc


def _only_line(doc: ConfirmationDocument) -> ConfirmationLine:
    (line,) = doc.lines
    return line


def test_everything_in_the_pdf() -> None:
    doc = _read_doc()
    line = _only_line(doc)
    assert (doc.usable, doc.unusable_reason, doc.values_checked) == (True, None, True)
    assert line.not_in_pdf == [] and line.item_fix is None
    assert line.quantity.flag == "ok" and line.date.flag == "ok"


def test_invented_suffix_falls_back_to_the_base_written() -> None:
    # the PDF shows only the base and the drawing number: the suffix "299" is invented
    doc = _read_doc(innova_item="N765432B299")
    line = _only_line(doc)
    assert (line.innova_item, line.item_fix) == ("N765432B", "not_in_pdf_base_used")
    assert line.not_in_pdf == ["innova_item"]
    assert doc.usable  # the code is fixed; it does not make the document unusable


def test_the_longest_code_of_the_base_from_the_evidence_wins() -> None:
    text = TEXT + "2  VT-0043  N765432B310  PZ 5\n3  N765432B311  PZ 6\n"
    evidence = "VT-0042 N765432B311 PZ 120"
    line = _only_line(_read_doc(text, innova_item="N765432B399", evidence=evidence))
    assert (line.innova_item, line.item_fix) == ("N765432B311", "not_in_pdf_base_used")
    line = _only_line(_read_doc(text, innova_item="N765432B399", evidence="no code here"))
    assert line.innova_item == "N765432B310"  # longest written; ties by order of the code


def test_invented_code_without_its_base_is_dropped() -> None:
    doc = _read_doc(innova_item="N111222C")
    line = _only_line(doc)
    assert (line.innova_item, line.item_fix) == (None, "not_in_pdf_dropped")
    assert line.not_in_pdf == ["innova_item"] and doc.usable


@pytest.mark.parametrize(
    ("field", "value", "attr"),
    [
        ("quantity_text", "1200", "quantity"),
        ("unit_price_text", "3,2600", "unit_price"),
        ("line_amount_text", "352,00", "line_amount"),
        ("date_text", "25/11/2025", "date"),
        ("requested_date_text", "21/11/2025", "requested_date"),
    ],
)
def test_invented_value_is_flagged_and_not_used(field: str, value: str, attr: str) -> None:
    doc = _read_doc(**{field: value})
    line = _only_line(doc)
    assert line.not_in_pdf == [field]
    assert getattr(line, attr).flag == "not_in_pdf"
    assert getattr(line, attr).text == value  # kept to be looked at
    # the other values are still compared: the check sees this one as unknown
    assert (doc.usable, doc.unusable_reason) == (True, None)
    assert (doc.values_returned, doc.values_ungrounded) == (8, 1)


def test_invented_supplier_item_makes_the_document_unusable() -> None:
    doc = _read_doc(supplier_item="VT-0099")
    assert _only_line(doc).not_in_pdf == ["supplier_item"]
    assert doc.unusable_reason == "values_not_in_pdf"


def test_case_and_spaces_do_not_matter() -> None:
    doc = _read_doc(supplier_item="vt-0042", innova_item="n765432b", date_text="24 / 11 / 2025")
    line = _only_line(doc)
    assert line.not_in_pdf == [] and doc.usable
    assert line.innova_item == "N765432B"


def test_the_evidence_is_not_checked() -> None:
    assert _read_doc(evidence="something the PDF does not say").usable


def test_values_not_checked_without_text() -> None:
    doc = _read_doc(text=None, quantity_text="9999")
    assert _only_line(doc).not_in_pdf == [] and doc.values_checked is False
    assert doc.unusable_reason == "no_text"


def test_codes_with_base() -> None:
    text = "N765432B Disegno N765432B-01 n765432b310 1234N765432B311 N765432C"
    assert codes_with_base(text, "N765432B") == ["N765432B310", "N765432B311", "N765432B"]
    assert codes_with_base(None, "N765432B") == []


def test_raw_text_keeps_what_the_cleaning_removes() -> None:
    """The default reader is the raw pdfplumber text: a line the cleaning of
    `attachments.read_pdf` drops (a contact line) is still there, so no false alarm."""
    filler = "Conferma d'ordine " + "materiale conforme " * 10
    pdf = make_pdf([f"{filler}\nTel. 0000 000000 referente acquisti", "N765432B  PZ 120"])
    cleaned = read_pdf(pdf, "conf.pdf")
    assert cleaned.status == "ok" and "referente" not in cleaned.text
    text = pdf_text(pdf)
    assert text is not None and "referente" in text and "N765432B" in text
    assert pdf_text(b"%PDF-1.4 broken") is None


# --- standing / blanket orders ----------------------------------------------------------------


@pytest.mark.parametrize(
    "label",
    [
        "Ordine aperto",
        "Rif. ordine aperto",
        "Rif.Ordine Aperto",
        "Open order",
        "Blanket order",
        "Ordine quadro",
        "Contratto quadro",
    ],
)
def test_standing_order_labels_are_discarded(label: str) -> None:
    assert ref_label_kind(label) == "discard"


def test_only_one_after_discarding() -> None:
    refs = [
        {"text": "0004321 del 11.07.24", "label": None},
        {"text": "123/A", "label": "Rif.Ordine Aperto"},
        {"text": "401234567", "label": "Codice Cliente"},
    ]
    answer = json.dumps({"documents": [_doc([], innova_order_refs=refs)]})
    reading = read_confirmation(PDFS, EMAIL_DATE, FakePdfExtractor(answer), 30)
    (doc,) = reading.documents
    assert doc.order_ref is not None and doc.order_ref_source == "only_one"
    assert (doc.order_ref.number, doc.order_ref.order_date) == ("0004321", date(2024, 7, 11))


def test_a_standing_order_alone_is_none() -> None:
    refs = [{"text": "123/A", "label": "Ordine aperto"}]
    answer = json.dumps({"documents": [_doc([], innova_order_refs=refs)]})
    (doc,) = read_confirmation(PDFS, EMAIL_DATE, FakePdfExtractor(answer), 30).documents
    assert (doc.order_ref, doc.order_ref_source) == (None, "none")


def test_quantity_kept_as_number() -> None:
    assert _only_line(_read_doc()).quantity.value == Decimal("120")


# --- dates with a time (first real run of the bridge) ------------------------------------------

# pdfplumber puts the date and its time apart (another column, another line)
TEXT_WITH_TIME = TEXT.replace("24/11/2025", "18/11/2024") + "Ora consegna\n00:00:00\n"


@pytest.mark.parametrize(
    ("date_text", "in_pdf"),
    [
        ("18/11/2024 00:00:00", True),  # the date is written in full, the time elsewhere
        ("18/11/2024 08:30", True),
        ("18.11.2024 00:00:00", True),  # another separator, same date
        ("19/11/2024 00:00:00", False),  # a date the text does not have
        ("18/11/2023 00:00:00", False),  # same day and month, another year
    ],
)
def test_a_date_is_found_by_its_value(date_text: str, in_pdf: bool) -> None:
    doc = _read_doc(TEXT_WITH_TIME, date_text=date_text)
    line = _only_line(doc)
    if in_pdf:
        assert line.not_in_pdf == [] and line.date.flag == "ok" and doc.usable
        assert line.date.value == date(2024, 11, 18)
    else:
        assert line.not_in_pdf == ["date_text"] and line.date.flag == "not_in_pdf"
        assert doc.usable  # flagged, not used


def test_a_day_and_month_alone_do_not_prove_a_date() -> None:
    text = TEXT.replace("24/11/2025", "18/11") + "Ora 00:00:00\n"
    line = _only_line(_read_doc(text, date_text="18/11/2024 00:00:00"))
    assert line.not_in_pdf == ["date_text"]


def test_requested_date_is_found_by_its_value_too() -> None:
    line = _only_line(_read_doc(TEXT, requested_date_text="20/11/2025 00:00:00"))
    assert line.not_in_pdf == [] and line.requested_date.value == date(2025, 11, 20)


def test_the_same_number_written_another_way_is_in_the_pdf() -> None:
    line = _only_line(_read_doc(TEXT, quantity_text="120,00"))  # the PDF writes 120
    assert line.not_in_pdf == [] and line.quantity.flag == "ok"
