"""Grounding: a value the model returns counts only when the PDF's own text layer shows it.

`PdfIndex` (pure), the reader's use of it (lines, header, counts), the text layer in the prompt,
repeated headers, a scrambled text layer, and the path to the verdict: an ungrounded value is
never part of a `matched`. Every code, number and date is invented.
"""

import datetime as dt
import json
from typing import Any

import pytest

from steps.confirmations.grounding import PdfIndex
from steps.confirmations.prompt import PROMPT_VERSION, SYSTEM, text_layer, user_text
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationReading,
    pdf_pages,
    read_confirmation,
    scrambled,
)
from steps.confirmations.schema import DOCUMENT_FIELDS, LINE_FIELDS
from steps.s03_po_line.confirmation_bridge import ContractPoSource, check_reading, to_check_line
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.engine.schema import EngineConfig
from tests.nightly_helpers import make_pdf

EMAIL_DATE = dt.date(2025, 11, 20)
PDFS = [("conf.pdf", b"%PDF-1.4 synthetic")]
SHIP = EngineConfig().ship_days

TEXT = (
    "CONFERMA D'ORDINE N. OC-0417/B del 18/11/2025  Vs. ordine 7342 del 03/11/2025\n"
    "Ns. offerta 9.146  Codice cliente 401234\n"
    "Pos  Codice  Vs. codice  Q.ta  UM  Prezzo  Sconto  Importo  Consegna\n"
    "1  VT-0042  N765432B  PZ  1.250  3,2500  10,0  3.656,25  24/11/2025\n"
    "2  VT-0050  PZ  40  12,50  0,0  500,00  2025-12-01\n"
    "3  VT-0061  NR10  7 600,00  16/07/247,60000\n"
)
INDEX = PdfIndex(TEXT)


# --- the index: numbers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "level"),
    [
        pytest.param("1.250", "exact", id="as_written"),
        pytest.param("1250", "normalized", id="thousands_dot_dropped"),
        pytest.param("1,250.00", "normalized", id="english_separators"),
        pytest.param("1250,00", "normalized", id="trailing_zeros"),
        pytest.param("3,2500", "exact", id="decimals_as_written"),
        pytest.param("3.25", "normalized", id="decimal_point_fewer_zeros"),
        pytest.param("€ 3,2500", "exact", id="currency_sign_ignored"),
        pytest.param("10,0 %", "exact", id="percent_sign_ignored"),
        pytest.param("3656.25", "normalized", id="amount_other_style"),
        pytest.param("40", "exact", id="whole_number"),
        pytest.param("40,00", "normalized", id="whole_number_with_decimals"),
        pytest.param("10", "exact", id="glued_to_letters_NR10"),
        pytest.param("7 600,00", "exact", id="thousands_with_a_space"),
        pytest.param("7,6", "normalized", id="decimal_glued_to_the_date_before"),
        # not written: found today only as a part of something else
        pytest.param("25", "ungrounded", id="inside_a_longer_number_1250"),
        pytest.param("5", "ungrounded", id="single_digit_of_other_numbers"),
        pytest.param("11", "ungrounded", id="the_month_of_a_date"),
        pytest.param("2025", "ungrounded", id="the_year_of_a_date"),
        pytest.param("1.251", "ungrounded", id="one_digit_off"),
        pytest.param("3,2600", "ungrounded", id="price_one_cent_off"),
        pytest.param("125", "ungrounded", id="not_12_50_without_its_comma"),
        pytest.param("12 pz circa", "ungrounded", id="text_that_is_not_written"),
        pytest.param(None, "exact", id="nothing_returned"),
        pytest.param("  ", "exact", id="blank"),
    ],
)
def test_number_grounding(value: str | None, level: str) -> None:
    assert INDEX.number(value) == level


# --- the index: dates, codes, order numbers ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value", "level"),
    [
        pytest.param("24/11/2025", dt.date(2025, 11, 24), "exact", id="as_written"),
        pytest.param("24 / 11 / 2025", dt.date(2025, 11, 24), "exact", id="spaces_apart"),
        pytest.param("24.11.25", dt.date(2025, 11, 24), "normalized", id="another_format"),
        pytest.param("2025-11-24", dt.date(2025, 11, 24), "normalized", id="iso_of_a_slash_date"),
        pytest.param("01/12/2025", dt.date(2025, 12, 1), "normalized", id="slash_of_an_iso_date"),
        pytest.param("24/11/2025 00:00", dt.date(2025, 11, 24), "normalized", id="with_a_time"),
        pytest.param("25/11/2025", dt.date(2025, 11, 25), "ungrounded", id="another_day"),
        pytest.param("24/11/2024", dt.date(2024, 11, 24), "ungrounded", id="another_year"),
        pytest.param("settimana 48", None, "ungrounded", id="text_not_written"),
        pytest.param(None, None, "exact", id="nothing_returned"),
    ],
)
def test_date_grounding(text: str | None, value: dt.date | None, level: str) -> None:
    assert INDEX.date(text, value) == level


@pytest.mark.parametrize(
    ("code", "level"),
    [
        pytest.param("VT-0042", "exact", id="as_written"),
        pytest.param("vt-0042", "exact", id="case_apart"),
        pytest.param("VT - 0042", "exact", id="spaces_apart"),
        pytest.param("OC-0417/B", "exact", id="document_number"),
        pytest.param("VT-004", "ungrounded", id="a_prefix_of_a_longer_code"),
        pytest.param("T-0042", "ungrounded", id="a_suffix_of_a_longer_code"),
        pytest.param("VT-0099", "ungrounded", id="not_written"),
        pytest.param(None, "exact", id="nothing_returned"),
    ],
)
def test_code_grounding(code: str | None, level: str) -> None:
    assert INDEX.code(code) == level


@pytest.mark.parametrize(
    ("number", "level"),
    [
        pytest.param("7342", "exact", id="as_written"),
        pytest.param("0007342", "exact", id="leading_zeros_apart"),
        pytest.param("9146", "exact", id="written_with_a_thousands_dot"),
        pytest.param("401234", "exact", id="another_run_of_digits"),
        pytest.param("734", "ungrounded", id="part_of_a_longer_number"),
        pytest.param("7343", "ungrounded", id="one_digit_off"),
        pytest.param(None, "exact", id="nothing_returned"),
    ],
)
def test_order_number_grounding(number: str | None, level: str) -> None:
    assert INDEX.order_number(number) == level


# --- the reader ---------------------------------------------------------------------------------


def _line(**values: Any) -> dict[str, Any]:
    line: dict[str, Any] = dict.fromkeys(LINE_FIELDS)
    line["date_kind"] = "delivery"
    return line | values


LINE_1 = {
    "innova_item": "N765432B",
    "supplier_item": "VT-0042",
    "quantity_text": "1.250",
    "unit_text": "PZ",
    "unit_price_text": "3,2500",
    "discount_text": "10,0",
    "line_amount_text": "3.656,25",
    "date_text": "24/11/2025",
}
REFS = [
    {"text": "7342 del 03/11/2025", "label": "Vs. ordine"},
    {"text": "9.146", "label": "Ns. offerta"},
]


def _doc(lines: list[dict[str, Any]], **values: Any) -> dict[str, Any]:
    doc: dict[str, Any] = dict.fromkeys(DOCUMENT_FIELDS)
    doc |= {
        "doc_type": "order_confirmation",
        "supplier_doc_number": "OC-0417/B",
        "supplier_doc_date_text": "18/11/2025",
        "innova_order_refs": REFS,
        "lines": lines,
    }
    return doc | values


class _Recorder:
    """A fake extractor that keeps what it was sent."""

    model = "fake"

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, str, list[Any]]] = []
        self.last_tokens = (100, 20)

    def extract_json_pdfs(self, system: str, user: str, pdfs: Any, *args: Any) -> str:
        self.calls.append((system, user, list(pdfs)))
        return self.answers[min(len(self.calls), len(self.answers)) - 1]


def _read(*docs: dict[str, Any], text: str | None = TEXT, **kw: Any) -> ConfirmationReading:
    extractor = _Recorder(json.dumps({"documents": list(docs)}))
    return read_confirmation(PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: text, **kw)


def _only(reading: ConfirmationReading) -> ConfirmationDocument:
    (doc,) = reading.documents
    return doc


def test_everything_grounded_is_counted() -> None:
    doc = _only(_read(_doc([_line(**LINE_1)])))
    assert (doc.usable, doc.not_in_pdf, doc.lines[0].not_in_pdf) == (True, [], [])
    # 2 order references, document number and date, and 7 values of the line
    assert (doc.values_returned, doc.values_ungrounded) == (11, 0)
    assert doc.order_ref is not None and doc.order_ref.number == "7342"


@pytest.mark.parametrize(
    ("field", "value", "attr"),
    [
        ("quantity_text", "1.300", "quantity"),
        ("unit_price_text", "3,2600", "unit_price"),
        ("discount_text", "12,0", "discount"),
        ("line_amount_text", "3.700,00", "line_amount"),
        ("date_text", "25/11/2025", "date"),
        ("requested_date_text", "19/11/2025", "requested_date"),
    ],
)
def test_an_ungrounded_value_is_flagged_and_the_rest_is_kept(
    field: str, value: str, attr: str
) -> None:
    doc = _only(_read(_doc([_line(**(LINE_1 | {field: value}))])))
    line = doc.lines[0]
    assert line.not_in_pdf == [field] and getattr(line, attr).flag == "not_in_pdf"
    assert doc.usable and doc.values_ungrounded == 1
    others = {"quantity", "unit_price", "date"} - {attr}
    assert all(getattr(line, name).flag == "ok" for name in others)


def test_an_order_reference_not_in_the_text_is_never_chosen() -> None:
    refs = [{"text": "7343", "label": "Vs. ordine"}, REFS[1]]
    doc = _only(_read(_doc([_line(**LINE_1)], innova_order_refs=refs)))
    assert doc.not_in_pdf == ["innova_order_refs"]
    assert [r.flag for r in doc.order_refs] == ["not_in_pdf", "ok"]
    assert (doc.order_ref, doc.order_ref_source) == (None, "none")
    assert doc.values_ungrounded == 1


def test_document_number_and_date_are_checked() -> None:
    doc = _only(
        _read(
            _doc(
                [_line(**LINE_1)],
                supplier_doc_number="OC-0418/B",
                supplier_doc_date_text="19/11/2025",
            )
        )
    )
    assert doc.not_in_pdf == ["supplier_doc_number", "supplier_doc_date_text"]
    assert doc.doc_date.flag == "not_in_pdf" and doc.values_ungrounded == 2
    assert doc.usable  # neither is compared with the order


def test_a_scan_is_not_counted() -> None:
    doc = _only(_read(_doc([_line(**LINE_1)]), text=None))
    assert (doc.values_checked, doc.values_returned, doc.unusable_reason) == (False, 0, "no_text")


# --- the path to the verdict --------------------------------------------------------------------


def _source(price: float = 3.25, qty: float = 1250) -> ContractPoSource:
    po = PoLine(
        "2025",
        "",
        "7342",
        "1",
        "S-0001",
        "N765432B",
        qty,
        dt.date(2025, 11, 3),
        dt.date(2025, 11, 24),
        None,
    )
    return ContractPoSource(PackageIndex([po], {}), {("2025", "", "7342", "1"): price})


def _verdict(line: dict[str, Any], **kw: Any) -> tuple[str, list[str]]:
    reading = _read(_doc([_line(**line)]))
    (check,) = check_reading(reading, _source(**kw), ship_days=SHIP)
    assert check.result is not None
    return check.result.verdict, [c.field for c in check.result.checks if c.status == "unknown"]


# without the discount the printed price is the net one: amount = quantity x price
NET = LINE_1 | {"discount_text": None, "line_amount_text": None}
TEXT_NET_AMOUNT = "4.062,50"  # not in TEXT: used as an invented amount


@pytest.mark.parametrize(
    ("line", "verdict", "unknown"),
    [
        pytest.param(NET, "matched", [], id="every_key_value_grounded"),
        pytest.param(NET | {"quantity_text": "1.300"}, "to_check", ["Quantity"], id="quantity"),
        pytest.param(
            NET | {"unit_price_text": "3,2600"}, "to_check", ["Unit price"], id="unit_price"
        ),
        pytest.param(NET | {"date_text": "25/11/2025"}, "to_check", ["Delivery date"], id="date"),
        pytest.param(NET | {"quantity_text": None}, "to_check", ["Quantity"], id="no_quantity"),
        pytest.param(NET | {"date_text": None}, "to_check", ["Delivery date"], id="no_date"),
        # a discount the PDF does not show, and no amount to tell gross from net: price unknown
        pytest.param(
            NET | {"discount_text": "12,0"}, "to_check", ["Unit price"], id="invented_discount"
        ),
        pytest.param(
            NET | {"discount_text": "10,0", "line_amount_text": TEXT_NET_AMOUNT},
            "to_check",
            ["Unit price"],
            id="invented_amount_with_a_discount",
        ),
    ],
)
def test_an_ungrounded_or_missing_key_value_is_never_matched(
    line: dict[str, Any], verdict: str, unknown: list[str]
) -> None:
    assert _verdict(line) == (verdict, unknown)


def test_a_real_difference_still_shows_beside_an_ungrounded_value() -> None:
    # the quantity is invented, the date is grounded and late: the date mismatch is reported
    line = NET | {"quantity_text": "1.300", "date_text": "2025-12-01"}
    reading = _read(_doc([_line(**line)]))
    (check,) = check_reading(reading, _source(), ship_days=SHIP)
    assert check.result is not None and check.result.verdict == "mismatch"
    assert [m.kind for m in check.result.mismatches] == ["date"]
    (quantity,) = [c for c in check.result.checks if c.field == "Quantity"]
    assert (quantity.status, quantity.confirmed_value) == ("unknown", "not in the PDF text")


def test_the_check_line_names_what_is_not_in_the_pdf() -> None:
    reading = _read(_doc([_line(**(NET | {"quantity_text": "1.300", "date_text": "25/11/2025"}))]))
    line = to_check_line(reading.documents[0].lines[0], EngineConfig(arrival="announced"))
    assert (line.quantity, line.delivery_date) == (None, None)
    assert line.unverified == ("quantity", "delivery_date")
    assert line.unit_price == 3.25


# --- the text layer in the prompt ----------------------------------------------------------------


def test_prompt_version_and_rules() -> None:
    assert PROMPT_VERSION == "conf-v6"
    assert "text layer" in SYSTEM and "still ONE document" in SYSTEM


def test_text_layer_blocks() -> None:
    text = text_layer([["first page", "second page"], None])
    assert "=== attachment-1.pdf, page 1 of 2 ===\nfirst page" in text
    assert "=== attachment-1.pdf, page 2 of 2 ===\nsecond page" in text
    assert "=== attachment-2.pdf: no text layer ===" in text


def test_user_text_without_a_text_layer_is_the_old_one() -> None:
    assert user_text(EMAIL_DATE) == user_text(EMAIL_DATE, page_texts=[None])
    assert "Text layer" not in user_text(EMAIL_DATE)


def test_the_text_layer_goes_out_with_the_pdfs() -> None:
    extractor = _Recorder(json.dumps({"documents": [_doc([_line(**LINE_1)])]}))
    read_confirmation(PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: TEXT)
    ((_, user, pdfs),) = extractor.calls
    assert [name for name, _ in pdfs] == ["attachment-1.pdf"]
    assert "=== attachment-1.pdf, page 1 of 1 ===" in user and "VT-0042" in user
    assert user.rstrip().endswith("record them with the tool.")  # the request comes last


def test_the_text_view_sends_no_pdf() -> None:
    extractor = _Recorder(json.dumps({"documents": [_doc([_line(**LINE_1)])]}))
    reading = read_confirmation(
        PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: TEXT, view="text"
    )
    ((_, user, pdfs),) = extractor.calls
    assert pdfs == [] and "not attached" in user and "VT-0042" in user
    assert reading.documents[0].usable


def test_the_text_view_needs_a_text_layer() -> None:
    extractor = _Recorder(json.dumps({"documents": [_doc([_line(**LINE_1)])]}))
    read_confirmation(PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: None, view="text")
    ((_, user, pdfs),) = extractor.calls
    assert len(pdfs) == 1 and "not attached" not in user


def test_pages_come_from_the_pdf_one_by_one() -> None:
    filler = "Conferma d'ordine " + "materiale conforme " * 10
    pdf = make_pdf([f"{filler}\nN765432B  PZ 120", f"{filler}\nN765433C  PZ 40"])
    pages = pdf_pages(pdf)
    assert pages is not None and len(pages) == 2
    assert "N765432B" in pages[0] and "N765433C" in pages[1]
    assert pdf_pages(b"%PDF-1.4 broken") is None


# --- repeated headers -----------------------------------------------------------------------------

LINE_2 = {
    "supplier_item": "VT-0050",
    "quantity_text": "40",
    "unit_price_text": "12,50",
    "date_text": "2025-12-01",
}


@pytest.mark.parametrize(
    ("second", "n_docs", "n_lines", "merged"),
    [
        pytest.param({}, 1, 2, 1, id="same_number_and_type"),
        pytest.param({"supplier_doc_number": "oc-0417 / b"}, 1, 2, 1, id="spaces_and_case"),
        pytest.param({"supplier_doc_number": "OC-0500/B"}, 2, 1, 0, id="another_number"),
        pytest.param({"supplier_doc_number": None}, 2, 1, 0, id="no_number"),
        pytest.param({"doc_type": "delivery_note"}, 2, 1, 0, id="another_type"),
    ],
)
def test_a_header_repeated_on_the_next_page_is_one_document(
    second: dict[str, Any], n_docs: int, n_lines: int, merged: int
) -> None:
    text = TEXT + "OC-0500/B\n"
    reading = _read(_doc([_line(**LINE_1)]), _doc([_line(**LINE_2)], **second), text=text)
    assert len(reading.documents) == n_docs
    first = reading.documents[0]
    assert (len(first.lines), first.merged_documents) == (n_lines, merged)
    if merged:
        assert [x.supplier_item for x in first.lines] == ["VT-0042", "VT-0050"]
        assert len(first.order_refs) == 2 and first.order_ref_source == "label"


def test_a_page_split_without_lines_does_not_leave_an_empty_document() -> None:
    reading = _read(_doc([_line(**LINE_1), _line(**LINE_2)]), _doc([]))
    doc = _only(reading)
    assert (len(doc.lines), doc.usable, doc.merged_documents) == (2, True, 1)


# --- a text layer that is not in reading order ---------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "C O N F E R M A  D ' O R D I N E  1 2 5 0  P Z  2 4 / 1 1", True, id="spaced"
        ),
        pytest.param(TEXT, False, id="a_normal_page"),
        pytest.param("a b c d e", False, id="too_short_to_tell"),
        pytest.param("", False, id="empty"),
    ],
)
def test_scrambled(text: str, expected: bool) -> None:
    assert scrambled(text) is expected
