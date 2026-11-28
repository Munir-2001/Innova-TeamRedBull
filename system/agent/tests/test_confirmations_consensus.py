"""Two readings of the same PDFs (`steps/confirmations/consensus.py`): what both give is kept,
what differs is flagged and never used. Fake extractor only; every value is invented."""

import datetime as dt
import json
from typing import Any

import pytest

from steps.confirmations.consensus import agree, read_twice
from steps.confirmations.read import ConfirmationReading, read_confirmation
from steps.confirmations.schema import DOCUMENT_FIELDS, LINE_FIELDS
from steps.s03_po_line.confirmation_bridge import ContractPoSource, check_reading
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.engine.schema import EngineConfig

EMAIL_DATE = dt.date(2025, 11, 20)
PDFS = [("conf.pdf", b"%PDF-1.4 synthetic")]
SHIP = EngineConfig().ship_days
TEXT = (
    "CONFERMA D'ORDINE N. OC-0417/B del 18/11/2025  Vs. ordine 7342  Vs. ordine 7350\n"
    "1  VT-0042  N765432B  PZ  120  130  3,2500  3,3000  24/11/2025  01/12/2025\n"
    "2  VT-0050  TH  5  40,00  24/11/2025\n"
    "Conferma N. OC-0500/B\n"
)

LINE = {
    "innova_item": "N765432B",
    "supplier_item": "VT-0042",
    "quantity_text": "120",
    "unit_text": "PZ",
    "unit_price_text": "3,2500",
    "date_text": "24/11/2025",
    "date_kind": "delivery",
}
LINE_2 = {
    "supplier_item": "VT-0050",
    "quantity_text": "40,00",
    "unit_text": "PZ",
    "date_text": "24/11/2025",
    "date_kind": "delivery",
}
REF = [{"text": "7342", "label": "Vs. ordine"}]


def _line(**values: Any) -> dict[str, Any]:
    line: dict[str, Any] = dict.fromkeys(LINE_FIELDS)
    line["date_kind"] = "unknown"
    return line | values


def _doc(lines: list[dict[str, Any]], **values: Any) -> dict[str, Any]:
    doc: dict[str, Any] = dict.fromkeys(DOCUMENT_FIELDS)
    doc |= {
        "doc_type": "order_confirmation",
        "supplier_doc_number": "OC-0417/B",
        "innova_order_refs": REF,
        "lines": [_line(**x) for x in lines],
    }
    return doc | values


class _Answers:
    """Returns the answers in turn; keeps the PDFs each call was sent."""

    model = "fake"

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.sent: list[int] = []
        self.last_tokens = (100, 20)

    def extract_json_pdfs(self, system: str, user: str, pdfs: Any, *args: Any) -> str:
        self.sent.append(len(pdfs))
        return self.answers[min(len(self.sent), len(self.answers)) - 1]


def _reading(*docs: dict[str, Any]) -> ConfirmationReading:
    answer = json.dumps({"documents": list(docs)})
    return read_confirmation(PDFS, EMAIL_DATE, _Answers(answer), 30, text_of=lambda _: TEXT)


def _agree(first: list[dict[str, Any]], second: list[dict[str, Any]]) -> ConfirmationReading:
    return agree(_reading(*first), _reading(*second))


# --- per value ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("second", "disagree"),
    [
        pytest.param({}, [], id="the_same"),
        pytest.param({"quantity_text": "120,00"}, [], id="the_same_number_written_another_way"),
        pytest.param({"date_text": "24.11.2025"}, [], id="the_same_date_written_another_way"),
        pytest.param({"quantity_text": "130"}, ["quantity"], id="another_quantity"),
        pytest.param({"unit_price_text": "3,3000"}, ["unit_price"], id="another_price"),
        pytest.param({"date_text": "01/12/2025"}, ["date"], id="another_date"),
        pytest.param({"quantity_text": None}, ["quantity"], id="only_the_first_has_it"),
        pytest.param(
            {"quantity_text": "130", "date_text": "01/12/2025"},
            ["quantity", "date"],
            id="two_values",
        ),
        pytest.param({"date_kind": "ship"}, ["date"], id="ship_or_delivery"),
        pytest.param({"unit_text": "TH"}, ["quantity", "unit_price"], id="pieces_or_thousands"),
    ],
)
def test_a_value_is_kept_only_when_both_readings_give_it(
    second: dict[str, Any], disagree: list[str]
) -> None:
    reading = _agree([_doc([LINE])], [_doc([LINE | second])])
    (doc,) = reading.documents
    (line,) = doc.lines
    assert reading.readings == 2 and doc.usable
    assert line.disagree == disagree
    for name in ("quantity", "unit_price", "date"):
        expected = "readings_disagree" if name in disagree else "ok"
        assert getattr(line, name).flag == expected, name
    assert set(line.other_reading) == set(disagree)


def test_both_texts_are_kept() -> None:
    reading = _agree([_doc([LINE])], [_doc([LINE | {"quantity_text": "130"}])])
    line = reading.documents[0].lines[0]
    assert (line.quantity.text, line.other_reading) == ("120", {"quantity": "130"})


def test_a_value_only_the_second_reading_has_is_not_taken() -> None:
    reading = _agree([_doc([LINE | {"quantity_text": None}])], [_doc([LINE])])
    line = reading.documents[0].lines[0]
    assert line.disagree == ["quantity"] and line.quantity.value is None
    assert line.other_reading == {"quantity": "120"}


# --- documents and lines --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("second", "usable", "reason"),
    [
        pytest.param([_doc([LINE, LINE_2])], True, None, id="the_same"),
        pytest.param([_doc([LINE])], False, "readings_disagree", id="a_line_less"),
        pytest.param([_doc([LINE_2, LINE])], False, "readings_disagree", id="another_order"),
        pytest.param(
            [_doc([LINE | {"innova_item": None}, LINE_2])],
            False,
            "readings_disagree",
            id="another_item",
        ),
        pytest.param([], False, "readings_disagree", id="no_document"),
        pytest.param(
            [_doc([LINE, LINE_2], doc_type="delivery_note")],
            False,
            "readings_disagree",
            id="not_a_confirmation_for_the_second",
        ),
        # the document number is not compared with the order: another number still pairs
        pytest.param(
            [_doc([LINE, LINE_2], supplier_doc_number="OC-0500/B")], True, None, id="other_number"
        ),
    ],
)
def test_documents_and_lines_must_be_the_same(
    second: list[dict[str, Any]], usable: bool, reason: str | None
) -> None:
    reading = _agree([_doc([LINE, LINE_2])], second)
    doc = reading.documents[0]
    assert (doc.usable, doc.unusable_reason) == (usable, reason)
    assert len(doc.lines) == 2  # the lines are kept to be looked at


def test_another_order_number_means_no_order_is_chosen() -> None:
    other = [{"text": "7350", "label": "Vs. ordine"}]
    reading = _agree([_doc([LINE])], [_doc([LINE], innova_order_refs=other)])
    doc = reading.documents[0]
    assert (doc.order_ref, doc.order_ref_source, doc.disagree) == (None, "ambiguous", ["order_ref"])


def test_a_failed_second_reading_confirms_nothing() -> None:
    first = _reading(_doc([LINE]))
    failed = ConfirmationReading(status="extractor_error", model="fake", n_pdfs=1)
    doc = agree(first, failed).documents[0]
    assert (doc.usable, doc.unusable_reason) == (False, "readings_disagree")


def test_a_document_that_was_not_usable_keeps_its_reason() -> None:
    reading = _agree([_doc([], doc_type="invoice")], [_doc([LINE])])
    assert reading.documents[0].unusable_reason == "not_a_confirmation"


# --- the reader with two readings, and the verdict ------------------------------------------------


def _source() -> ContractPoSource:
    po = PoLine(
        "2025",
        "",
        "7342",
        "1",
        "S-0001",
        "N765432B",
        120.0,
        EMAIL_DATE,
        dt.date(2025, 11, 24),
        None,
    )
    return ContractPoSource(PackageIndex([po], {}), {("2025", "", "7342", "1"): 3.25})


@pytest.mark.parametrize(
    ("second", "verdict"),
    [
        pytest.param({}, "matched", id="both_readings_agree"),
        pytest.param({"quantity_text": "130"}, "to_check", id="the_quantity_differs"),
        pytest.param({"date_text": "01/12/2025"}, "to_check", id="the_date_differs"),
    ],
)
def test_read_twice_never_matches_on_a_value_that_differs(
    second: dict[str, Any], verdict: str
) -> None:
    answers = [json.dumps({"documents": [_doc([line])]}) for line in (LINE, LINE | second)]
    extractor = _Answers(*answers)
    reading = read_twice(PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: TEXT)
    assert extractor.sent == [1, 0]  # the PDFs, then the text layer alone
    assert reading.readings == 2 and reading.tokens == (200, 40)
    (check,) = check_reading(reading, _source(), ship_days=SHIP)
    assert check.result is not None and check.result.verdict == verdict


def test_read_twice_reads_once_when_there_is_nothing_to_compare() -> None:
    extractor = _Answers(json.dumps({"documents": [_doc([LINE], doc_type="invoice")]}))
    reading = read_twice(PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: TEXT)
    assert extractor.sent == [1] and reading.readings == 1
