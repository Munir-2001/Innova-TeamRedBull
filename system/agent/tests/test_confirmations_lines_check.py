"""Step 2e: document type and usability, Innova codes in odd forms, thousands units and the
deterministic check of the lines the model skipped (with the one retry).

All codes, numbers and texts are invented; they only have the SHAPE of what the test on real
documents showed (a long table read in part, a code with a drawing number, "0.100 TH", ...).
"""

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from steps.confirmations.read import ConfirmationReading, check_lines, read_confirmation
from steps.confirmations.schema import DOCUMENT_FIELDS, DOCUMENT_SCHEMA, LINE_FIELDS
from steps.shared.llm.provider import FakePdfExtractor
from tests.nightly_helpers import make_pdf

EMAIL_DATE = date(2025, 11, 20)
PDFS = [("conf.pdf", b"%PDF-1.4 synthetic")]


def _line(**values: Any) -> dict[str, Any]:
    line: dict[str, Any] = dict.fromkeys(LINE_FIELDS)
    line["date_kind"] = "unknown"
    return line | values


def _doc(lines: list[dict[str, Any]], **values: Any) -> dict[str, Any]:
    doc: dict[str, Any] = dict.fromkeys(DOCUMENT_FIELDS)
    doc |= {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": lines}
    return doc | values


def _answer(*docs: dict[str, Any]) -> str:
    return json.dumps({"documents": list(docs)})


def _code(k: int) -> str:
    return f"N{900100 + k}A"


def _code_line(k: int) -> dict[str, Any]:
    code = _code(k)
    return _line(innova_item=code, quantity_text="10", evidence=f"{code} PZ 10")


# A long table: 30 Innova codes over three pages
TABLE_TEXT = "\n".join(f"{k + 1:>3}  {_code(k)}  RACCORDO  PZ 10  24/11/2025" for k in range(30))


class _Answers:
    """Returns the answers in turn and records the user text of each call."""

    model = "fake"

    def __init__(self, *answers: str, tokens: tuple[int, int] = (1000, 200)) -> None:
        self.answers, self.users = list(answers), []
        self.last_tokens = tokens

    def extract_json_pdfs(self, system: str, user: str, *args: Any) -> str:
        self.users.append(user)
        return self.answers[min(len(self.users), len(self.answers)) - 1]


def _read(extractor: Any, text: str | None = TABLE_TEXT, retry: bool = True) -> ConfirmationReading:
    return read_confirmation(
        PDFS, EMAIL_DATE, extractor, 30, retry_missing=retry, text_of=lambda _: text
    )


# --- document type and usability -------------------------------------------------------------


@pytest.mark.parametrize(
    ("doc_type", "lines", "usable", "reason"),
    [
        ("order_confirmation", [_code_line(0)], True, None),
        ("innova_purchase_order", [_code_line(0)], False, "not_a_confirmation"),
        ("email", [_code_line(0)], False, "not_a_confirmation"),
        ("delivery_note", [_code_line(0)], False, "not_a_confirmation"),
        ("order_confirmation", [], False, "no_lines"),
    ],
)
def test_usable(doc_type: str, lines: list[dict[str, Any]], usable: bool, reason: str) -> None:
    reading = _read(FakePdfExtractor(_answer(_doc(lines, doc_type=doc_type))), text=_code(0))
    (doc,) = reading.documents
    assert doc.doc_type == doc_type and len(doc.lines) == len(lines)  # lines kept to look at
    assert (doc.usable, doc.unusable_reason) == (usable, reason)


def test_new_doc_types_are_in_the_schema() -> None:
    enum = DOCUMENT_SCHEMA["properties"]["doc_type"]["enum"]
    assert "innova_purchase_order" in enum and "email" in enum


# --- Innova codes --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # a drawing number in place of the code, the full code on the next line (evidence)
        (
            {"innova_item": "N123456B-02", "evidence": "N123456B-02 Disegno\nN123456B389 PZ 4"},
            ("N123456B389", "from_evidence"),
        ),
        ({"innova_item": "N123456A-01"}, ("N123456A", "drawing_suffix_stripped")),
        ({"innova_item": "N123456H_05"}, ("N123456H", "drawing_suffix_stripped")),
        ({"innova_item": "n123456a"}, ("N123456A", None)),
        # empty: the one code of the evidence (e.g. after "Codice materiale del cliente")
        (
            {
                "supplier_item": "VT-0042",
                "evidence": "VT-0042 Codice materiale del cliente N123456C",
            },
            ("N123456C", "from_evidence"),
        ),
        # empty and the supplier field holds the Innova code: as before
        ({"supplier_item": "N123456D"}, ("N123456D", "swapped")),
        # two codes in the evidence: no choice
        (
            {"supplier_item": "VT-0042", "evidence": "N123456C N123456E"},
            (None, "no_innova_code"),
        ),
    ],
)
def test_item_code_forms(line: dict[str, Any], expected: tuple[str | None, str | None]) -> None:
    reading = _read(FakePdfExtractor(_answer(_doc([_line(**line)]))), text=None)
    (got,) = reading.documents[0].lines
    assert (got.innova_item, got.item_fix) == expected


# --- thousands -------------------------------------------------------------------------------


def test_thousand_unit() -> None:
    line = _line(quantity_text="0.100", unit_text="TH", unit_price_text="45,00")
    reading = _read(FakePdfExtractor(_answer(_doc([line]))), text=None)
    (got,) = reading.documents[0].lines
    assert (got.quantity.text, got.quantity.value) == ("0.100", Decimal("100.000"))
    assert (got.unit_text, got.unit, got.unit_converted) == ("TH", "NR", "TH")
    assert got.unit_price.value == Decimal("45.00")  # as written: per thousand
    assert got.unit_price_per_piece == Decimal("0.045")


def test_pieces_are_not_converted() -> None:
    reading = _read(FakePdfExtractor(_answer(_doc([_line(quantity_text="5", unit_text="PZ")]))))
    (got,) = reading.documents[0].lines
    assert (got.quantity.value, got.unit_converted, got.unit_price_per_piece) == (
        Decimal("5"),
        None,
        None,
    )


# --- missing lines -------------------------------------------------------------------------


def test_thirty_lines_two_read_is_codes_missing() -> None:
    extractor = _Answers(_answer(_doc([_code_line(0), _code_line(17)])))
    reading = _read(extractor, retry=False)
    (doc,) = reading.documents
    assert (reading.lines_check, doc.lines_check) == ("codes_missing", "codes_missing")
    assert len(doc.missing_codes) == 28 and _code(0) not in doc.missing_codes
    assert (doc.usable, doc.unusable_reason) == (False, "codes_missing")
    assert len(extractor.users) == 1 and not reading.retried


def test_all_thirty_read_is_ok() -> None:
    reading = _read(FakePdfExtractor(_answer(_doc([_code_line(k) for k in range(30)]))))
    (doc,) = reading.documents
    assert (doc.lines_check, doc.missing_codes, doc.usable) == ("ok", [], True)
    assert not reading.retried


def test_code_in_the_header_only_counts_when_in_the_evidence() -> None:
    text = f"Conferma d'ordine  rif. {_code(1)}\n{_code(0)}  PZ 10"
    in_evidence = _line(innova_item=_code(0), evidence=f"{_code(0)} PZ 10 (kit {_code(1)})")
    reading = _read(FakePdfExtractor(_answer(_doc([in_evidence]))), text=text)
    assert reading.lines_check == "ok" and reading.documents[0].usable
    # the same text, but the header code is nowhere in the lines read: flagged, never "ok"
    reading = _read(FakePdfExtractor(_answer(_doc([_code_line(0)]))), text=text, retry=False)
    assert (reading.lines_check, reading.missing_codes) == ("codes_missing", ["N900101A"])


def test_code_forms_in_the_text_match_the_lines() -> None:
    # the text writes a drawing suffix and lower case; the line holds the full code
    text = "Disegno n123456b-02\nN123456B389  PZ 4"
    line = _line(innova_item="N123456B389", evidence="N123456B389 PZ 4")
    reading = _read(FakePdfExtractor(_answer(_doc([line]))), text=text)
    assert reading.lines_check == "ok"


def test_no_text_cannot_be_checked() -> None:
    reading = _read(FakePdfExtractor(_answer(_doc([_code_line(0)]))), text=None)
    (doc,) = reading.documents
    assert (doc.lines_check, doc.missing_codes) == ("no_text", [])
    # a scan: read from the image, but nothing can be verified without text
    assert (doc.usable, doc.unusable_reason, doc.values_checked) == (False, "no_text", False)
    assert not reading.retried


def test_check_lines_with_two_pdfs_one_scanned() -> None:
    assert check_lines([_code(0), None], []) == ("codes_missing", [_code(0)])
    assert check_lines(["no codes here", None], []) == ("no_text", [])
    assert check_lines([], []) == ("no_text", [])
    assert check_lines(["no codes here"], []) == ("ok", [])


def test_retry_that_improves_is_kept_and_tokens_add_up() -> None:
    first = _answer(_doc([_code_line(0), _code_line(1)]))
    second = _answer(_doc([_code_line(k) for k in range(29)]))
    extractor = _Answers(first, second, tokens=(1000, 200))
    reading = _read(extractor)
    assert len(extractor.users) == 2
    assert "report a line for each" not in extractor.users[0]
    assert "report a line for each" in extractor.users[1]
    # the text layer (every code) comes first; the codes asked for come after it
    asked = extractor.users[1].rsplit("report a line for each", 1)[1]
    assert _code(2) in asked and _code(0) not in asked
    assert (reading.retried, reading.retry_kept) == (True, True)
    assert reading.missing_codes == [_code(29)] and len(reading.documents[0].lines) == 29
    assert reading.tokens == (2000, 400)
    assert not reading.documents[0].usable  # still one missing: still to check


def test_retry_that_does_not_improve_keeps_the_first() -> None:
    first = _answer(_doc([_code_line(0), _code_line(1)]))
    worse = _answer(_doc([_code_line(0)]))
    extractor = _Answers(first, worse)
    reading = _read(extractor)
    assert (reading.retried, reading.retry_kept) == (True, False)
    assert len(reading.documents[0].lines) == 2 and len(reading.missing_codes) == 28
    assert reading.tokens == (2000, 400)


def test_retry_with_a_broken_answer_keeps_the_first() -> None:
    extractor = _Answers(_answer(_doc([_code_line(0)])), "not json {")
    reading = _read(extractor)
    assert reading.status == "ok" and reading.retried and not reading.retry_kept
    assert len(reading.documents[0].lines) == 1


def test_retry_that_finds_everything() -> None:
    extractor = _Answers(
        _answer(_doc([_code_line(0)])), _answer(_doc([_code_line(k) for k in range(30)]))
    )
    reading = _read(extractor)
    assert reading.retry_kept and reading.lines_check == "ok" and reading.documents[0].usable


def test_the_real_pdf_text_layer_is_read() -> None:
    """The default `text_of`: pdfplumber on a synthetic PDF with three pages of codes."""
    pages = [TABLE_TEXT.splitlines()[k : k + 10] for k in (0, 10, 20)]
    pdf = make_pdf(["\n".join(page) for page in pages])
    reading = read_confirmation(
        [("conf.pdf", pdf)],
        EMAIL_DATE,
        FakePdfExtractor(_answer(_doc([_code_line(0), _code_line(25)]))),
        30,
        retry_missing=False,
    )
    assert reading.lines_check == "codes_missing" and len(reading.missing_codes) == 28
