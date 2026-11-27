"""Dates confirmed in the quoted / forwarded part of an email (`quoted_dates`, 27 Nov): the
quoted blocks and their writer's side, the precedence of the new part, the builder setting and
the contract value. Invented codes only (the builder tests' accounts and items, example
domains)."""

from dataclasses import dataclass
from datetime import date

import pytest

from steps.s02_delay_event.clean import (
    CONFIRMED,
    clean_line,
    contract_date_status,
    date_status,
)
from steps.s02_delay_event.llm_v3 import V3Line, cut, quoted_blocks
from steps.s03_po_line.delay_events import DelayEventsResult, EmailInput, build_delay_events
from steps.s03_po_line.link import PackageIndex
from steps.shared.nightly.config import LinkingConfig
from tests.test_delay_events_builder import (
    CATALOGUE,
    ITEM_X,
    MAPPED,
    OWN,
    PO_LINES,
    _email,
    _line,
    _reading,
)

ED = date(2025, 5, 10)
NEW = date(2025, 6, 20)
SUPPLIER_HEADER = "Da: Ufficio vendite <vendite@supplier-0001.example>"
OWN_HEADER = "Da: Acquisti <acquisti@innova.example>"
NAME_HEADER = "Da: Ufficio vendite"


# ---- 1. quoted blocks and the writer's side ---------------------------------------------------
@dataclass(frozen=True)
class BlockCase:
    name: str
    body: str
    expected: tuple[str, ...]  # the side of each block, in order


BLOCK_CASES = (
    BlockCase("no_quote", "ok, grazie", ()),
    BlockCase(
        "supplier_address", f"ok\n{SUPPLIER_HEADER}\nInviato: lunedì\nnuova data", ("supplier",)
    ),
    BlockCase(
        "own_address", f"ok\n{OWN_HEADER}\nA: vendite@supplier-0001.example\ntesto", ("own",)
    ),
    BlockCase("own_subdomain", "ok\nFrom: x <x@mail.innova.example>\ntesto", ("own",)),
    BlockCase(
        "name_only_header", f"ok\n{NAME_HEADER}\nA: acquisti@innova.example\ntesto", ("unknown",)
    ),
    BlockCase(
        "original_message_from_below",
        "ok\n-----Original Message-----\nFrom: v <v@supplier-0001.example>\nSent: Monday\ntesto",
        ("supplier",),
    ),
    BlockCase("marked_lines", "ok\n> consegna il 20/06/2025\n> saluti", ("unknown",)),
    BlockCase(
        "reply_chain",
        f"ok\n{OWN_HEADER}\ndomanda\n{SUPPLIER_HEADER}\nrisposta",
        ("own", "supplier"),
    ),
    BlockCase(
        "wrote_line",
        "ok\nIl 01/05/2025 Vendite <v@supplier-0001.example> ha scritto:\ntesto",
        ("supplier",),
    ),
)


@pytest.mark.parametrize("case", BLOCK_CASES, ids=lambda c: c.name)
def test_quoted_blocks_side(case: BlockCase) -> None:
    blocks = quoted_blocks(case.body, OWN)
    assert tuple(side for _, side in blocks) == case.expected
    # the blocks are what `cut` drops: the new part is never in them
    assert all(not text.startswith("ok") for text, _ in blocks)
    assert cut(case.body).startswith("ok")


# ---- 2. precedence: the new part wins, Innova's blocks never confirm --------------------------
@dataclass(frozen=True)
class StatusCase:
    name: str
    new_part: str
    quoted: tuple[tuple[str, str], ...]
    expected: tuple[date, str]
    pdf: str = ""
    new: date = NEW


Q_SUPPLIER = ("consegna il 20/06/2025", "supplier")
Q_UNKNOWN = ("consegna il 20/06/2025", "unknown")
Q_OWN = ("ci serve il 20/06/2025", "own")
STATUS_CASES = (
    StatusCase("new_part_wins", "nuova data 20/06/2025", (Q_SUPPLIER,), (NEW, "explicit")),
    StatusCase("supplier_block", "ok", (Q_SUPPLIER,), (NEW, "explicit_quoted")),
    StatusCase("unknown_block", "ok", (Q_UNKNOWN,), (NEW, "confirmed_quoted")),
    StatusCase("own_block_never", "ok", (Q_OWN,), (NEW, "not_in_text")),
    StatusCase("supplier_beats_unknown", "ok", (Q_UNKNOWN, Q_SUPPLIER), (NEW, "explicit_quoted")),
    StatusCase("own_and_supplier", "ok", (Q_OWN, Q_SUPPLIER), (NEW, "explicit_quoted")),
    StatusCase("off", "ok", (), (NEW, "not_in_text")),
    StatusCase("pdf_wins", "ok", (Q_SUPPLIER,), (NEW, "explicit_pdf"), pdf="20/06/2025"),
    StatusCase(
        # a near relative date in the new part is recomputed: the quoted date does not override it
        "relative_in_new_part_wins",
        "arriva domani",
        (("consegna il 14/05/2025", "supplier"),),
        (date(2025, 5, 11), "relative_recomputed"),
        new=date(2025, 5, 14),
    ),
    StatusCase("far_relative_then_quoted", "settimana 30", (Q_SUPPLIER,), (NEW, "explicit_quoted")),
    StatusCase(
        "other_date_in_quote", "ok", (("consegna il 27/06/2025", "supplier"),), (NEW, "not_in_text")
    ),
)


@pytest.mark.parametrize("case", STATUS_CASES, ids=lambda c: c.name)
def test_quoted_date_status(case: StatusCase) -> None:
    assert date_status(case.new, case.new_part, ED, case.pdf, case.quoted) == case.expected


def test_quoted_statuses_are_confirmed_and_explicit_in_the_contract() -> None:
    for status in ("explicit_quoted", "confirmed_quoted"):
        assert status in CONFIRMED
        assert contract_date_status(status) == "explicit"
    assert contract_date_status("explicit_pdf") == "explicit"
    assert contract_date_status("relative_ok") == "relative_ok"


def test_clean_line_fallback_reads_quoted_blocks() -> None:
    line = V3Line.model_validate({"item_code": ITEM_X, "date_later": "2025-06-20"})
    cleaned, _ = clean_line(1, line, ED, "vedi sotto", fallback=(), quoted=(Q_UNKNOWN,))
    assert (cleaned.new_date, cleaned.date_status) == (NEW, "confirmed_quoted")
    assert cleaned.date_confirmed


# ---- 3. the builder setting --------------------------------------------------------------------
def _build(emails: list[EmailInput], on: bool) -> DelayEventsResult:
    linking = LinkingConfig(quoted_dates=on)
    index = PackageIndex(PO_LINES, CATALOGUE, linking)
    return build_delay_events(emails, index, linking, MAPPED, own_domains=OWN)


@dataclass(frozen=True)
class BuilderCase:
    name: str
    body: str
    on: bool
    events: int
    line_status: str


QUOTED_BODY = f"vedi sotto\n{SUPPLIER_HEADER}\nconsegna prevista il 20/06/2025"
BUILDER_CASES = (
    BuilderCase("off_drops_quoted_date", QUOTED_BODY, False, 0, "not_in_text"),
    BuilderCase("on_supplier_block", QUOTED_BODY, True, 1, "explicit_quoted"),
    BuilderCase(
        "on_name_only_block",
        f"vedi sotto\n{NAME_HEADER}\nconsegna prevista il 20/06/2025",
        True,
        1,
        "confirmed_quoted",
    ),
    BuilderCase(
        "on_own_block_only",
        f"vedi sotto\n{OWN_HEADER}\nci serve il 20/06/2025",
        True,
        0,
        "not_in_text",
    ),
    BuilderCase(
        "on_new_part_unchanged",
        "consegna prevista il 20/06/2025",
        True,
        1,
        "explicit",
    ),
)


@pytest.mark.parametrize("case", BUILDER_CASES, ids=lambda c: c.name)
def test_builder_quoted_dates(case: BuilderCase) -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X))
    result = _build([_email("e1", 10, reading, body=case.body)], case.on)
    assert len(result.events) == case.events
    assert [r["date_status"] for r in result.lines] == [case.line_status]
    # Part A carries no quoted value: the event says `explicit`, the line keeps the detail
    assert all(e["date_status"] == "explicit" for e in result.events)
    for status in ("explicit_quoted", "confirmed_quoted"):
        assert result.counts[f"date_{status}"] == (1 if case.line_status == status else 0)
