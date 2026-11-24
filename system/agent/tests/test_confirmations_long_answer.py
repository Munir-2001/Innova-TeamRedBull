"""Step 2g: a reading cut at max_tokens. The error says why (no document text), the tokens are
kept, one retry asks for short evidence, and a failed reading is `not_checked`, not `no_text`.

No network: the extractors are fakes. All values are invented.
"""

import json
from datetime import date
from typing import Any

import pytest

from steps.confirmations.prompt import TOO_LONG
from steps.confirmations.read import ConfirmationReading, read_confirmation
from steps.confirmations.schema import DOCUMENT_FIELDS, EVIDENCE_MAX, LINE_FIELDS
from steps.shared.llm.haiku import HaikuError, HaikuTimeout
from steps.shared.llm.provider import FakePdfExtractor, PdfExtractionError

EMAIL_DATE = date(2025, 11, 20)
PDFS = [("conf.pdf", b"%PDF-1.4 synthetic")]
TEXT = "Conferma d'ordine\nN900100A  VT-0042  PZ 10  24/11/2025\n"


def _answer(evidence: str = "N900100A VT-0042 PZ 10 24/11/2025") -> str:
    line: dict[str, Any] = dict.fromkeys(LINE_FIELDS)
    line |= {
        "date_kind": "unknown",
        "innova_item": "N900100A",
        "supplier_item": "VT-0042",
        "quantity_text": "10",
        "date_text": "24/11/2025",
        "evidence": evidence,
    }
    doc: dict[str, Any] = dict.fromkeys(DOCUMENT_FIELDS)
    doc |= {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": [line]}
    return json.dumps({"documents": [doc]})


class _Steps:
    """Each call: an exception to raise or an answer to return; tokens set before raising, as
    `HaikuProvider.extract_json_pdfs` does."""

    model = "fake"

    def __init__(self, *steps: Exception | str, tokens: tuple[int, int] = (5000, 16000)) -> None:
        self.steps, self.users = list(steps), []
        self.tokens = tokens
        self.last_tokens: tuple[int, int] | None = None

    def extract_json_pdfs(self, system: str, user: str, *args: Any) -> str:
        self.users.append(user)
        step = self.steps[len(self.users) - 1]
        self.last_tokens = self.tokens
        if isinstance(step, Exception):
            raise step
        return step


def _cut() -> PdfExtractionError:
    return PdfExtractionError("no usable reading: stop_reason=max_tokens", "max_tokens")


def _read(extractor: Any, text: str | None = TEXT) -> ConfirmationReading:
    return read_confirmation(PDFS, EMAIL_DATE, extractor, 30, text_of=lambda _: text)


@pytest.mark.parametrize(
    ("exc", "error_type"),
    [
        (PdfExtractionError("x", "refusal"), "PdfExtractionError:refusal"),
        (PdfExtractionError("x", "no_tool_use"), "PdfExtractionError:no_tool_use"),
        (PdfExtractionError("x"), "PdfExtractionError:no_tool_use"),
        (HaikuError("refusal"), "HaikuError:refusal"),
        (HaikuTimeout("timeout"), "HaikuTimeout:timeout"),
        (HaikuError("api:RateLimitError:429"), "HaikuError:api:RateLimitError:429"),
    ],
)
def test_error_type_and_tokens_without_retry(exc: Exception, error_type: str) -> None:
    extractor = _Steps(exc, tokens=(300, 20))
    reading = _read(extractor)
    assert (reading.status, reading.error_type) == ("extractor_error", error_type)
    assert reading.tokens == (300, 20)  # counted although the answer was discarded
    assert reading.lines_check == "not_checked" and reading.documents == []
    assert len(extractor.users) == 1 and not reading.retried_too_long


def test_cut_answer_is_retried_once_with_short_evidence() -> None:
    extractor = _Steps(_cut(), _answer(), tokens=(5000, 16000))
    reading = _read(extractor)
    assert len(extractor.users) == 2
    assert TOO_LONG not in extractor.users[0] and TOO_LONG in extractor.users[1]
    assert "Keep evidence under 80 characters per line" in extractor.users[1]
    assert reading.status == "ok" and reading.retried_too_long and reading.error_type is None
    assert reading.tokens == (10000, 32000)  # both calls
    assert reading.lines_check == "ok" and reading.documents[0].usable


def test_the_cloud_provider_cut_is_retried_too() -> None:
    """`HaikuProvider` raises `HaikuError("max_tokens")` for a cut answer: the same one retry."""
    extractor = _Steps(HaikuError("max_tokens"), _answer(), tokens=(5000, 16000))
    reading = _read(extractor)
    assert len(extractor.users) == 2 and TOO_LONG in extractor.users[1]
    assert reading.status == "ok" and reading.retried_too_long
    assert reading.tokens == (10000, 32000)


def test_cut_twice_stays_an_extractor_error() -> None:
    extractor = _Steps(_cut(), _cut(), tokens=(5000, 16000))
    reading = _read(extractor)
    assert len(extractor.users) == 2
    assert (reading.status, reading.error_type) == (
        "extractor_error",
        "PdfExtractionError:max_tokens",
    )
    assert reading.tokens == (10000, 32000) and reading.retried_too_long
    assert reading.lines_check == "not_checked"


def test_no_codes_retry_after_the_too_long_retry() -> None:
    text = TEXT + "N900101A  PZ 4\n"  # a second code the answer has no line for
    extractor = _Steps(_cut(), _answer())
    reading = _read(extractor, text=text)
    assert len(extractor.users) == 2  # at most two calls per reading
    assert reading.lines_check == "codes_missing" and not reading.retried


def test_bad_answers_are_not_checked() -> None:
    for answer in ("not json {", json.dumps({"documents": "x"})):
        reading = _read(FakePdfExtractor(answer))
        assert reading.status in ("invalid_json", "schema_error")
        assert reading.lines_check == "not_checked"


def test_no_text_is_only_for_pdfs_without_text() -> None:
    reading = _read(FakePdfExtractor(_answer()), text=None)
    assert reading.status == "ok" and reading.lines_check == "no_text"


def test_evidence_is_cut_at_160() -> None:
    assert EVIDENCE_MAX == 160
    reading = _read(FakePdfExtractor(_answer(evidence="N900100A " + "x" * 400)))
    evidence = reading.documents[0].lines[0].evidence
    assert evidence is not None and len(evidence) == 160
