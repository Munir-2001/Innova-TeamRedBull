"""Linking fixes of 25 Nov (devset50 step 2): the confirmed date fallback, stale residual lines
ranked last, supplier promises labelled solicitation, the sister-line choice. Invented codes
only (the builder tests' accounts and items, example domains)."""

from dataclasses import dataclass
from datetime import date

import pytest

from steps.s02_delay_event.clean import clean_line
from steps.s02_delay_event.llm_v3 import V3Line
from steps.s03_po_line.delay_events import DelayEventsResult, EmailInput, build_delay_events
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.nightly.config import LinkingConfig, SenderConfig
from tests.test_delay_events_builder import (
    CATALOGUE,
    ITEM_X,
    ITEM_Y,
    MAPPED,
    OWN,
    PO_LINES,
    _email,
    _keys,
    _line,
    _reading,
)

SENT = date(2025, 5, 10)


def _build(
    emails: list[EmailInput],
    linking: LinkingConfig | None = None,
    sender_cfg: SenderConfig = MAPPED,
    po_lines: tuple[PoLine, ...] = PO_LINES,
) -> DelayEventsResult:
    linking = linking or LinkingConfig()
    index = PackageIndex(po_lines, CATALOGUE, linking)
    return build_delay_events(emails, index, linking, sender_cfg, own_domains=OWN)


# ---- 1. date fallback, confirmed dates only ----------------------------------------------------
@dataclass(frozen=True)
class FallbackCase:
    name: str
    line: dict[str, object]
    fallback: tuple[str | None, ...] | None
    text: str
    expected: tuple[str | None, str]  # (new_date, date_status)


FALLBACK_CASES = (
    FallbackCase(
        "split_later_confirmed",
        {"date_later": "2025-06-20", "date_now": "2025-06-12"},
        (),
        "il resto il 20/06/2025",
        ("2025-06-20", "explicit"),
    ),
    FallbackCase(
        "split_earlier_when_later_not_in_text",
        {"date_later": "2025-06-25", "date_now": "2025-06-12"},
        (),
        "una parte il 12/06/2025",
        ("2025-06-12", "explicit"),
    ),
    FallbackCase(
        "proposed_date",
        {},
        ("2025-06-20", None),
        "consegna prevista il 20/06/2025",
        ("2025-06-20", "explicit"),
    ),
    FallbackCase(
        "other_lines_date_after_unconfirmed_proposed",
        {},
        ("2025-06-30", "2025-06-20"),
        "consegna prevista il 20/06/2025",
        ("2025-06-20", "explicit"),
    ),
    FallbackCase("nothing_confirmed", {}, ("2025-06-30", None), "nessuna data", (None, "none")),
    FallbackCase("outside_window", {}, ("2027-06-20",), "consegna il 20/06/2027", (None, "none")),
    FallbackCase(
        "model_date_wins_even_unconfirmed",
        {"new_date": "2025-06-25"},
        ("2025-06-20",),
        "consegna prevista il 20/06/2025",
        ("2025-06-25", "not_in_text"),
    ),
    FallbackCase(
        "off", {"date_later": "2025-06-20"}, None, "il resto il 20/06/2025", (None, "none")
    ),
)


@pytest.mark.parametrize("case", FALLBACK_CASES, ids=lambda c: c.name)
def test_date_fallback(case: FallbackCase) -> None:
    line = V3Line.model_validate({"item_code": ITEM_X, **case.line})
    cleaned, _ = clean_line(1, line, SENT, case.text, fallback=case.fallback)
    got = (cleaned.new_date.isoformat() if cleaned.new_date else None, cleaned.date_status)
    assert got == case.expected
    if "new_date" not in case.line:
        assert cleaned.new_date_model is None  # a fallback date can be told apart


def test_date_fallback_in_pdf_counts() -> None:
    line = V3Line.model_validate({"item_code": ITEM_X, "date_later": "2025-06-20"})
    cleaned, _ = clean_line(1, line, SENT, "vedi allegato", "Consegna 20/06/2025", fallback=())
    assert (cleaned.new_date, cleaned.date_status) == (date(2025, 6, 20), "explicit_pdf")


@pytest.mark.parametrize(("on", "events"), [(True, 2), (False, 1)])
def test_builder_uses_the_other_lines_date(on: bool, events: int) -> None:
    # line 2 has no date of its own; line 1's date is written in the email
    reading = _reading(
        _line(order_number="500", item_code=ITEM_X),
        _line(order_number="500", item_code=ITEM_Y, new_date=None),
    )
    result = _build([_email("e1", 10, reading)], LinkingConfig(date_fallback=on))
    assert len(result.events) == events
    assert result.counts["date_fallback"] == (1 if on else 0)


def test_builder_fallback_needs_a_confirmed_date() -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X, new_date=None)).model_copy(
        update={"proposed_date": "2025-07-01"}  # not written in the email
    )
    result = _build([_email("e1", 10, reading)])
    assert result.events == []
    assert [r["date_status"] for r in result.lines] == ["none"]
    assert _keys(result.lines) == [(1, "500", "1", "line", "llm_order")]
