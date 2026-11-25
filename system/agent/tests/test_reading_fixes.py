"""Deterministic reading fixes (devset50 step 2, 25 Nov): items named in the text, the rule
reader of a reply's quoted supplier block, and both in the delay-event builder behind their
settings. Invented codes and example domains only."""

from dataclasses import dataclass, replace
from datetime import date

import pytest

from steps.s02_delay_event.llm_v3 import V3Line
from steps.s03_po_line.delay_events import build_delay_events
from steps.s03_po_line.link import PackageIndex
from steps.s03_po_line.reading_fixes import (
    OpenItems,
    line_numbers,
    quoted_block,
    quoted_reading,
    text_items,
)
from steps.shared.nightly.config import LinkingConfig
from tests.test_delay_events_builder import (
    CATALOGUE,
    ITEM_X,
    ITEM_Y,
    MAPPED,
    OWN,
    PO_LINES,
    S1,
    S3,
    _email,
    _line,
    _reading,
)

SENT = date(2025, 5, 10)
INDEX = PackageIndex(PO_LINES, CATALOGUE, LinkingConfig())
OPEN = OpenItems(INDEX)


# ---- text_items -------------------------------------------------------------------------------
@dataclass(frozen=True)
class TextCase:
    name: str
    lines: tuple[dict[str, object], ...]
    text: str
    accounts: frozenset[str]
    expected: tuple[str, ...] | None  # the new lines' items, None = not applied


TEXT_CASES = (
    TextCase(
        "names_two_items",
        ({"item_code": None},),
        f"righe {ITEM_Y} e {ITEM_X}",
        frozenset({S1}),
        (ITEM_X, ITEM_Y),
    ),
    TextCase(
        "unknown_item_replaced",
        ({"item_code": "ZZZ9999999"},),
        f"art. {ITEM_X}",
        frozenset({S1}),
        (ITEM_X,),
    ),
    TextCase(
        "catalogue_item_kept", ({"item_code": ITEM_Y},), f"art. {ITEM_X}", frozenset({S1}), None
    ),
    # ITEM_X is not on an open line of this sender's supplier
    TextCase(
        "other_suppliers_item", ({"item_code": None},), f"art. {ITEM_X}", frozenset({S3}), None
    ),
    TextCase("no_sender_account", ({"item_code": None},), f"art. {ITEM_X}", frozenset(), None),
    TextCase("no_item_in_text", ({"item_code": None},), "consegna slitta", frozenset({S1}), None),
)


@pytest.mark.parametrize("case", TEXT_CASES, ids=lambda c: c.name)
def test_text_items(case: TextCase) -> None:
    reading = _reading(*(_line(order_number="500", **fields) for fields in case.lines))
    fixed = text_items(reading, case.text, INDEX, OPEN, case.accounts, SENT)
    if case.expected is None:
        assert fixed is None
        return
    assert fixed is not None
    assert tuple(line.item_code for line in fixed) == case.expected
    # the other fields come from the reading's lines
    assert {line.order_number for line in fixed} == {"500"}


def test_text_items_open_at_the_email_date() -> None:
    # every line of the item received before the email: not open, not named
    received = tuple(replace(p, d_received=date(2025, 5, 1)) for p in PO_LINES)
    index = PackageIndex(received, CATALOGUE, LinkingConfig())
    reading = _reading(_line(item_code=None))
    assert (
        text_items(reading, f"art. {ITEM_X}", index, OpenItems(index), frozenset({S1}), SENT)
        is None
    )


@pytest.mark.parametrize(
    ("old", "n", "expected"),
    [((1, 3, 4), 3, (1, 3, 4)), ((1, 3), 4, (1, 3, 4, 5)), ((2, 5), 1, (2,)), ((), 2, (1, 2))],
)
def test_line_numbers(old: tuple[int, ...], n: int, expected: tuple[int, ...]) -> None:
    assert line_numbers(old, n) == expected


# ---- quoted block and rule reader -------------------------------------------------------------
QUOTED = (
    "Ok, grazie.\n\n"
    "Il giorno 09/05/2025 ha scritto:\n"
    "> Da: Fornitore <info@supplier-0001.example>\n"
    "> Inviato: 09/05/2025\n"
    ">\n"
    f"> Vs ordine 25/500 articolo {ITEM_X}: la consegna slitta al 20/06/2025.\n"
    "> Cordiali saluti\n"
)


@dataclass(frozen=True)
class QuotedCase:
    name: str
    body: str
    expected: tuple[tuple[str | None, str | None, str | None, str], ...] | None
    # per line: (item, order, new date, date kind); None = no reading


QUOTED_CASES = (
    QuotedCase("supplier_block", QUOTED, ((ITEM_X, "25/500", "2025-06-20", "arrival"),)),
    QuotedCase("no_quote", "Ok, grazie.", None),
    QuotedCase("nothing_to_link", "Ok.\n> Buongiorno, tutto bene.\n", None),
    QuotedCase(
        "ship_cue_and_order_word",
        "Ok\n> merce pronta per spedizione il 30/05, ordine n. 500\n",
        ((None, "500", "2025-05-30", "ship"),),
    ),
    QuotedCase(
        "latest_date_without_cue",
        f"Ok\n> {ITEM_X} {ITEM_Y}: 12/06/2025 oppure 19/06/2025\n",
        ((ITEM_X, None, "2025-06-19", "unknown"), (ITEM_Y, None, "2025-06-19", "unknown")),
    ),
    QuotedCase(
        "date_out_of_window",
        f"Ok\n> {ITEM_X} slitta al 20/06/2026\n",
        ((ITEM_X, None, None, "unknown"),),
    ),
)


@pytest.mark.parametrize("case", QUOTED_CASES, ids=lambda c: c.name)
def test_quoted_reading(case: QuotedCase) -> None:
    reading = quoted_reading(case.body, CATALOGUE, SENT)
    if case.expected is None:
        assert reading is None
        return
    assert reading is not None
    got = tuple((ln.item_code, ln.order_number, ln.new_date, ln.date_kind) for ln in reading.lines)
    assert got == case.expected
    assert (reading.event_type, reading.confidence) == ("new_delivery_date", "medium")


def test_quoted_block_drops_marks_and_headers() -> None:
    block = quoted_block(QUOTED)
    assert block.startswith("Vs ordine 25/500")
    assert ">" not in block and "Inviato" not in block


# ---- in the builder ---------------------------------------------------------------------------
@pytest.mark.parametrize(("on", "lines"), [(True, 1), (False, 0)])
def test_builder_quoted_reader(on: bool, lines: int) -> None:
    linking = LinkingConfig(quoted_reader=on)
    index = PackageIndex(PO_LINES, CATALOGUE, linking)
    reply = _email("r1", 10, None, sender="innova.example", body=QUOTED)
    result = build_delay_events([reply], index, linking, MAPPED, own_domains=OWN)
    assert len(result.lines) == lines
    assert result.counts["quoted_reader"] == lines
    if on:
        # linked by the quoted order; the date is only in the quote, so no event (held change)
        [row] = result.lines
        assert (row["n"], row["r"], row["date_status"]) == ("500", "1", "not_in_text")
        assert result.events == []


def test_builder_quoted_reader_skips_a_reply_with_its_parent() -> None:
    linking = LinkingConfig(quoted_reader=True)
    index = PackageIndex(PO_LINES, CATALOGUE, linking)
    parent = _email("p1", 9, None)
    reply = _email("r1", 10, None, sender="innova.example", body=QUOTED, in_reply_to="p1")
    result = build_delay_events([parent, reply], index, linking, MAPPED, own_domains=OWN)
    assert result.lines == [] and result.counts["quoted_reader"] == 0


@pytest.mark.parametrize(("on", "items"), [(True, [ITEM_X, ITEM_Y]), (False, [None])])
def test_builder_text_items(on: bool, items: list[str | None]) -> None:
    linking = LinkingConfig(text_items=on)
    index = PackageIndex(PO_LINES, CATALOGUE, linking)
    reading = _reading(V3Line.model_validate({"new_date": "2025-06-20", "date_kind": "arrival"}))
    body = f"consegna prevista il 20/06/2025 per {ITEM_X} e {ITEM_Y}"
    email = replace(_email("e1", 10, reading, body=body), line_nos=(3,))
    result = build_delay_events([email], index, linking, MAPPED, own_domains=OWN)
    assert [r["item"] for r in result.lines] == items
    if on:
        assert [r["line_no"] for r in result.lines] == [3, 4]  # the stored number first
        assert len(result.events) == 2
