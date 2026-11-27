"""Per-line cleaning and PO-line candidates of the extraction step (ports of silver's rules)."""

from datetime import date

import pytest

from steps.s02_delay_event.clean import (
    clean_date,
    clean_line,
    clean_str,
    date_status,
    num_in_text,
    parse_order,
    split_status,
)
from steps.s02_delay_event.llm_v3 import V3Line, cut, user_prompt
from steps.s03_po_line.link import PackageIndex, PoLine, candidates, qty_scope
from steps.shared.dates import explicit_dates, mentions_date, relative_dates

ED = date(2025, 6, 10)  # a Tuesday


@pytest.mark.parametrize(
    ("value", "back", "expected"),
    [
        (None, 30, (None, 0)),
        ("2025-06-30", 30, (date(2025, 6, 30), 0)),
        ("2025-06-30T00:00:00", 30, (date(2025, 6, 30), 0)),
        ("2025-04-01", 30, (None, 1)),
        ("2025-04-01", 365, (date(2025, 4, 1), 0)),
        ("2026-07-01", 30, (None, 1)),
        ("30/06/2025", 30, (None, 1)),
    ],
)
def test_clean_date(value: str | None, back: int, expected: tuple[date | None, int]) -> None:
    assert clean_date(value, ED, back_days=back) == expected


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("consegna 30/06/2025", date(2025, 6, 30)),
        ("consegna 30.06.25", date(2025, 6, 30)),
        ("ready on 30/6", date(2025, 6, 30)),
        ("arrivo il 30 giugno", date(2025, 6, 30)),
        ("delivery 3 july 2025", date(2025, 7, 3)),
        ("ETA 2025-07-04", date(2025, 7, 4)),
        ("Liefertermin 26. November 2025", date(2025, 11, 26)),
        ("livraison le 3 juillet", date(2025, 7, 3)),
        ("ships November 26, 2025", date(2025, 11, 26)),
        ("Lieferung KW-frei: 4. Dezember", date(2025, 12, 4)),
    ],
)
def test_explicit_dates(text: str, day: date) -> None:
    assert day in explicit_dates(text, ED)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # month first: never before a unit word (#59, item 1; #60 reads every language)
        ("ships May 12, 2025", {date(2025, 5, 12)}),
        ("eta december 3rd 2025", {date(2025, 12, 3)}),
        ("may 12 units", set()),
        ("June 3 pcs left", set()),
        ("june 30 m of cable", set()),
        ("July 4 days late", set()),
        ("August 10% surcharge", set()),
        ("mai 15 giorni", set()),  # German month, Italian duration
        ("marzo 15 pezzi", set()),
        # day first keeps every language
        ("15 mai 2025", {date(2025, 5, 15)}),
        ("15 marzo 2025", {date(2025, 3, 15)}),
    ],
)
def test_month_first_dates(text: str, expected: set[date]) -> None:
    assert explicit_dates(text, ED) == expected


def test_explicit_dates_skip_impossible_dates() -> None:
    assert explicit_dates("31/02/2025 and 45 marzo", ED) == set()


@pytest.mark.parametrize(
    "text",
    [
        "may 12 units",  # a month name, then a quantity with its unit
        "marzo 15 pezzi",
        "Lieferung Mai 3 Stk",
        "giugno 20 pz",
        "luglio 4,5 kg",  # a decimal quantity
        "aprile 1.200 pcs",
        "maggio 10 %",
        "we may 2 weeks late",  # "may" the verb
        "it may 12 days slip",
        "the order may 15",
        "troops march 3",
        "non arriva mai 5",
    ],
)
def test_a_month_name_before_a_number_is_not_always_a_date(text: str) -> None:
    assert explicit_dates(text, ED) == set()


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("ships November 26, 2025", date(2025, 11, 26)),
        ("consegna giugno 30", date(2025, 6, 30)),
        ("May 12", date(2025, 5, 12)),  # a date cell of its own
        ("delivery: May 12", date(2025, 5, 12)),
        ("on May 12", date(2025, 5, 12)),
        ("ETA may 12th", date(2025, 5, 12)),  # an ordinal
        ("we confirm may 12, 2026", date(2026, 5, 12)),  # a year
        ("planned for March 3", date(2025, 3, 3)),
        ("by may 12,2026", date(2026, 5, 12)),
        ("July 4 (Friday)", date(2025, 7, 4)),
    ],
)
def test_a_month_name_before_a_day_is_still_a_date(text: str, day: date) -> None:
    assert day in explicit_dates(text, ED)


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("spediamo oggi", ED),
        ("arriva domani", date(2025, 6, 11)),
        ("dopodomani", date(2025, 6, 12)),
        ("venerdì", date(2025, 6, 13)),
        ("next monday", date(2025, 6, 16)),
        ("entro 10 gg", date(2025, 6, 20)),
        ("within 10 days", date(2025, 6, 24)),  # 10 working days
        ("tra 2 settimane", date(2025, 6, 24)),
        ("settimana 27", date(2025, 6, 30)),
        ("wk 27", date(2025, 7, 4)),
        ("fine mese", date(2025, 6, 30)),
    ],
)
def test_relative_dates(text: str, day: date) -> None:
    assert day in relative_dates(text, ED)


def test_relative_week_numbers_out_of_range_are_ignored() -> None:
    assert relative_dates("week 54", ED) == set()


def test_end_of_month_in_december_rolls_the_year() -> None:
    assert date(2025, 12, 31) in relative_dates("end of the month", date(2025, 12, 5))


@pytest.mark.parametrize(
    ("text", "value", "found"),
    [
        ("1.200 pz", 1200, True),
        ("1,200 pcs", 1200, True),
        ("2,5 kg", 2.5, True),
        ("qty 120", 1200, False),
        ("anything", None, False),
    ],
)
def test_num_in_text(text: str, value: float | None, found: bool) -> None:
    assert num_in_text(text, value) is found


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("25/00123", ([2025], 123)),
        # silver quirk kept for parity (reported): the YY/N rule matches the order date's
        # "23/01" first, so "N del dd/mm/yyyy" reads as year 2023, number 1
        ("ordine 456 del 23/01/2025", ([2023], 1)),
        ("456 del 23/01/25", ([2023], 1)),
        ("456 del 3/1/2025", ([2025], 456)),
        ("PO 1234", ([2025, 2024], 1234)),
        ("19/00001", ([2025, 2024], 1)),  # YY below 20 is no PO year: the trailing number
        ("no number", None),
    ],
)
def test_parse_order(value: str | None, expected: tuple[list[int], int] | None) -> None:
    assert parse_order(value, ED) == expected


@pytest.mark.parametrize(
    ("value", "expected"), [(None, None), (" n/a ", None), ("-", None), (" pz ", "pz")]
)
def test_clean_str(value: str | None, expected: str | None) -> None:
    assert clean_str(value) == expected


@pytest.mark.parametrize(
    ("new", "text", "expected"),
    [
        (None, "", (None, "none")),
        (date(2025, 6, 30), "nuova data 30/06/2025", (date(2025, 6, 30), "explicit")),
        (date(2025, 6, 11), "arriva domani", (date(2025, 6, 11), "relative_ok")),
        (date(2025, 6, 14), "arriva domani", (date(2025, 6, 11), "relative_recomputed")),
        (date(2025, 6, 30), "arriva domani", (date(2025, 6, 30), "not_confirmed")),
        (date(2025, 6, 30), "nessuna data", (date(2025, 6, 30), "not_in_text")),
    ],
)
def test_date_status(new: date | None, text: str, expected: tuple[date | None, str]) -> None:
    assert date_status(new, text, ED) == expected


def test_date_status_says_when_the_date_is_only_in_a_pdf() -> None:
    body, pdf = "vedi allegato", "N123456A  PZ 10  30/06/2025"
    assert date_status(date(2025, 6, 30), body, ED, pdf) == (date(2025, 6, 30), "explicit_pdf")
    assert date_status(date(2025, 6, 30), "nuova data 30/06", ED, pdf)[1] == "explicit"
    # a week number in the PDF still confirms a relative date
    assert date_status(date(2025, 6, 23), body, ED, "KW 26")[1] == "relative_ok"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("settimana 48", True),
        ("2025-11-26", True),
        ("26 novembre", True),
        ("Tel. +39 0461 000000", False),
        ("IBAN IT60X0542811101000000123456", False),
        ("31/02/2025", False),  # not a calendar date
    ],
)
def test_mentions_date(text: str, expected: bool) -> None:
    assert mentions_date(text) is expected


@pytest.mark.parametrize(
    ("args", "status"),
    [
        ((10.0, None, None, None, None), "none"),
        ((10.0, 10.0, date(2025, 6, 20), None, None), "copy_removed"),
        ((10.0, 4.0, date(2025, 6, 20), 6.0, date(2025, 7, 1)), "split"),
        ((10.0, 4.0, None, None, None), "partial_fields"),
    ],
)
def test_split_status(args: tuple, status: str) -> None:  # type: ignore[type-arg]
    assert split_status(*args)[0] == status


def test_copy_of_the_normal_delivery_is_dropped() -> None:
    assert split_status(10.0, 10.0, date(2025, 6, 20), None, None) == ("copy_removed", None, None)


def test_clean_line_counts_nulled_dates_and_confirms_the_date() -> None:
    model = V3Line(
        order_number="25/00123",
        item_code=" c100107a ",
        quantity=1200,
        unit="pz",
        old_date="2025-05-30",
        new_date="2025-06-30",
        qty_now=400,
        date_now="2024-01-01",
    )
    cleaned, nulled = clean_line(1, model, ED, "nuova data 30/06/2025 per 1.200 pz")
    assert nulled == 1  # date_now out of range
    assert cleaned.item == "C100107A" and cleaned.order_n == 123 and cleaned.order_years == "2025"
    assert cleaned.qty_status == "in_text" and cleaned.date_status == "explicit"
    assert cleaned.date_confirmed and not cleaned.new_date_weekend
    assert cleaned.split_status == "partial_fields"


def test_cut_drops_quoted_history() -> None:
    body = "Nuova data 30/06.\n> old quoted\nIl 01/06/2025 Mario ha scritto:\nold text"
    assert cut(body) == "Nuova data 30/06."
    assert cut(None) == ""


def test_user_prompt_layout_and_truncation() -> None:
    prompt, truncated, pdf_cut = user_prompt(
        ED,
        "Ritardo",
        "x" * 6001,
        [(date(2025, 6, 2), True, "Quando arriva?"), (date(2025, 6, 1), False, "ok")],
    )
    lines = prompt.splitlines()
    assert lines[0] == "Email date: 2025-06-10 (Tuesday)" and lines[1] == "Subject: Ritardo"
    assert "[2025-06-02, from Innova] Quando arriva?" in prompt
    assert "[2025-06-01, from other party] ok" in prompt
    assert lines[-2] == "--- Email to read ---" and truncated and not pdf_cut


def _po(
    n: str,
    r: str,
    supplier: str,
    qty: float,
    ordered: date,
    original: date,
    received: date | None = None,
) -> PoLine:
    return PoLine("2025", "", n, r, supplier, "C100107A", qty, ordered, original, received)


PO = {
    "order": _po("123", "1", "S1", 100.0, date(2025, 5, 1), date(2025, 6, 5)),
    "main": _po("200", "1", "S2", 50.0, date(2025, 5, 2), date(2025, 6, 6)),
    "other": _po("300", "1", "S3", 70.0, date(2025, 5, 3), date(2025, 6, 7)),
    "later": _po("400", "1", "S3", 70.0, date(2025, 6, 20), date(2025, 7, 7)),
    "received": _po("500", "1", "S3", 70.0, date(2025, 4, 3), date(2025, 5, 7), date(2025, 5, 9)),
    "too_late": _po("600", "1", "S3", 70.0, date(2025, 8, 3), date(2025, 9, 7)),
    "same_order": _po("123", "2", "S1", 30.0, date(2025, 5, 1), date(2025, 6, 9)),
}
INDEX = PackageIndex(
    PO.values(), {"C100107A": ("S2", ""), "C100114A": ("S1", "S2"), "C1001": ("", "")}
)


def test_candidates_rank_order_number_then_main_supplier_then_any() -> None:
    found = candidates(
        INDEX,
        item="C100107A",
        order_n=123,
        order_years="2025",
        quantity=None,
        old_date=None,
        sent=ED,
    )
    names = [(c.po.n, c.po.r, c.match_level, c.match_confidence) for c in found]
    assert names == [
        # two lines of the item on the quoted order that nothing in the email tells apart:
        # the pick is capped at medium (sister_lines, 25 Nov)
        ("123", "1", "llm_order", "medium"),
        ("123", "2", "llm_order", "high"),
        ("200", "1", "item_main_supplier_unique", "medium"),
        ("300", "1", "item_any_supplier_unique", "medium"),
        # entered after the email: ranked last; silver keeps 'medium' for item-level matches
        ("400", "1", "item_any_supplier_unique", "medium"),
    ]
    assert [c.rank for c in found] == [1, 2, 3, 4, 5]


def test_quantity_and_old_date_break_ties() -> None:
    found = candidates(
        INDEX,
        item="C100107A",
        order_n=123,
        order_years="2025",
        quantity=30.0,
        old_date=None,
        sent=ED,
    )
    assert (found[0].po.r, found[0].qty_hit) == ("2", True)


def test_an_order_entered_after_the_email_lowers_confidence_only() -> None:
    found = candidates(
        INDEX,
        item="C100107A",
        order_n=400,
        order_years="2025",
        quantity=None,
        old_date=None,
        sent=ED,
    )
    assert (found[0].po.n, found[0].match_level, found[0].match_confidence) == (
        "400",
        "llm_order",
        "medium",
    )


def test_no_item_no_candidates() -> None:
    assert (
        candidates(
            INDEX, item=None, order_n=None, order_years=None, quantity=None, old_date=None, sent=ED
        )
        == []
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ("C100107A", ("C100107A", None)),
        ("C100107AX", ("C100107A", "catalogue_prefix")),
        ("C100114", ("C100114A", "unique_extension")),
        ("ZZZZZZZZ", ("ZZZZZZZZ", None)),
        (None, (None, None)),
    ],
)
def test_fix_item(item: str | None, expected: tuple[str | None, str | None]) -> None:
    assert INDEX.fix_item(item) == expected


def test_fix_item_without_catalogue_keeps_the_code() -> None:
    assert PackageIndex.empty().fix_item("C1") == ("C1", None)


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        (None, "none:no_item"),
        ("ZZZ", "none:item_not_in_catalogue"),
        ("C100114A", "none:item_never_on_a_po"),
        ("C100107A", "none:no_open_po_line_at_email_date"),
    ],
)
def test_no_match_reason(item: str | None, reason: str) -> None:
    assert INDEX.no_match_reason(item) == reason


@pytest.mark.parametrize(
    ("quantity", "status", "expected"),
    [
        (None, "none", ("none", 100.0)),
        (80.0, "not_in_text", ("not_in_text", 100.0)),
        (104.0, "in_text", ("line", 104.0)),
        (100000.0, "in_text", ("number_format_fix", 100.0)),
        (130.0, "in_text", ("po_item_total", 100.0)),
        (170.0, "in_text", ("mismatch", 100.0)),
    ],
)
def test_qty_scope(quantity: float | None, status: str, expected: tuple[str, float]) -> None:
    pick = candidates(
        INDEX,
        item="C100107A",
        order_n=123,
        order_years="2025",
        quantity=None,
        old_date=None,
        sent=ED,
    )[0]
    assert qty_scope(INDEX, quantity, status, pick) == expected


def test_qty_scope_without_a_pick() -> None:
    assert qty_scope(INDEX, 5.0, "in_text", None) == ("none", None)
