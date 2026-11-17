"""Order-confirmation check (`steps/s03_po_line/confirmation_check.py`, issue #53), table-driven.

All codes, prices and dates are invented."""

from dataclasses import replace
from datetime import date

import pytest

from steps.s03_po_line.confirmation_check import (
    ConfirmationConfig,
    ConfirmationLine,
    EmailUpdate,
    PoConfirmLine,
    apply_email_updates,
    base_code,
    check_confirmation,
    parse_date,
    to_float,
)

D1 = date(2026, 3, 2)
D2 = date(2026, 3, 9)

PO = (
    PoConfirmLine(1, "KA-100", 100, 2.00, None, D1, supplier_item_code="S-77"),
    PoConfirmLine(2, "KB-200", 50, 10.00, 10.0, D2),  # net 9.00
)
A = ConfirmationLine("KA-100", "S-77", "valve", 100, 2.00, None, D1)
B = ConfirmationLine("KB-200", "", "gasket", 50, 10.00, 10.0, D2)


def _with(line: ConfirmationLine, **kw: object) -> ConfirmationLine:
    return replace(line, **kw)


CASES = [
    # id, confirmation lines, PO lines, email updates, verdict, mismatch kinds, a note fragment
    ("exact_match", [A, B], PO, [], "matched", [], None),
    (
        "net_price_after_discount",
        [A, _with(B, unit_price=9.0, discount_pct=None)],
        PO,
        [],
        "matched",
        [],
        None,
    ),
    ("price_within_tolerance", [_with(A, unit_price=2.004), B], PO, [], "matched", [], None),
    (
        "revision_suffix_and_star",
        [_with(A, customer_item_code="*ka-100/1"), B],
        PO,
        [],
        "matched",
        [],
        None,
    ),
    ("matched_by_supplier_code", [_with(A, customer_item_code=""), B], PO, [], "matched", [], None),
    (
        "split_deliveries",
        [_with(A, quantity=60), _with(A, quantity=40), B],
        PO,
        [],
        "matched",
        [],
        None,
    ),
    (
        "split_one_part_late",
        [_with(A, quantity=60), _with(A, quantity=40, delivery_date=date(2026, 3, 10)), B],
        PO,
        [],
        "mismatch",
        ["date"],
        None,
    ),
    # parts that do not sum to the PO quantity are no split: the first pairs, the rest is extra
    (
        "split_sum_short",
        [_with(A, quantity=60), _with(A, quantity=30), B],
        PO,
        [],
        "mismatch",
        ["quantity", "extra_line"],
        None,
    ),
    ("quantity_differs", [_with(A, quantity=90), B], PO, [], "mismatch", ["quantity"], None),
    (
        "hidden_quantity",
        [_with(A, quantity=None), B],
        PO,
        [],
        "matched",
        [],
        "Quantity not readable",
    ),
    (
        "zero_quantity_is_hidden",
        [_with(A, quantity=0), B],
        PO,
        [],
        "matched",
        [],
        "Quantity not readable",
    ),
    ("hidden_price", [_with(A, unit_price=None), B], PO, [], "matched", [], None),
    ("hidden_date", [_with(A, delivery_date=None), B], PO, [], "matched", [], None),
    ("lower_price_is_a_note", [_with(A, unit_price=1.90), B], PO, [], "matched", [], "LOWER price"),
    ("higher_price", [_with(A, unit_price=2.10), B], PO, [], "mismatch", ["price"], None),
    (
        "no_price_on_po",
        [A, B],
        (replace(PO[0], unit_price=None), PO[1]),
        [],
        "matched",
        [],
        "the PO has no price",
    ),
    (
        "no_price_anywhere",
        [_with(A, unit_price=None), B],
        (replace(PO[0], unit_price=None), PO[1]),
        [],
        "matched",
        [],
        "Neither the PO nor the confirmation",
    ),
    ("missing_line", [A], PO, [], "mismatch", ["missing_line"], None),
    (
        "extra_line",
        [A, B, ConfirmationLine("KZ-999", "S-99", "spare", 7, 1.0, None, D1)],
        PO,
        [],
        "mismatch",
        ["extra_line"],
        None,
    ),
    (
        "wrong_item",
        [A, ConfirmationLine("KZ-999", "S-99", "spare", 50, 9.0, None, D2)],
        PO,
        [],
        "mismatch",
        ["wrong_item"],
        None,
    ),
    (
        "extra_and_missing_other_qty",
        [A, ConfirmationLine("KZ-999", "S-99", "spare", 7, 9.0, None, D2)],
        PO,
        [],
        "mismatch",
        ["extra_line", "missing_line"],
        None,
    ),
    (
        "late_date_medium",
        [_with(A, delivery_date=date(2026, 3, 5)), B],
        PO,
        [],
        "mismatch",
        ["date"],
        None,
    ),
    (
        "early_date_is_a_note",
        [_with(A, delivery_date=date(2026, 2, 25)), B],
        PO,
        [],
        "matched",
        [],
        "5 days earlier",
    ),
    (
        "email_update_fixes_late_pdf_date",
        [_with(A, delivery_date=date(2026, 3, 30)), B],
        PO,
        [EmailUpdate("delivery_date", "02/03/2026", "KA-100", 100, "quote-1")],
        "matched",
        [],
        None,
    ),
    (
        "email_update_makes_late",
        [A, B],
        PO,
        [EmailUpdate("delivery_date", "2026-03-30", "KB-200", None, "quote-2")],
        "mismatch",
        ["date"],
        None,
    ),
    (
        "email_update_unknown_field",
        [A, B],
        PO,
        [EmailUpdate("colour", "red", "KA-100", None, "quote-3")],
        "matched",
        [],
        "unknown field 'colour'",
    ),
    (
        "email_update_ambiguous",
        [A, B],
        PO,
        [EmailUpdate("delivery_date", "2026-03-30", "", None, "quote-4")],
        "matched",
        [],
        "could not be matched",
    ),
    ("po_not_found", [A, B], None, [], "mismatch", ["po_not_found"], None),
]


@pytest.mark.parametrize(
    ("lines", "po", "updates", "verdict", "kinds", "note"),
    [pytest.param(*c[1:], id=c[0]) for c in CASES],
)
def test_check_table(
    lines: list[ConfirmationLine],
    po: tuple[PoConfirmLine, ...] | None,
    updates: list[EmailUpdate],
    verdict: str,
    kinds: list[str],
    note: str | None,
) -> None:
    res = check_confirmation(lines, po, email_updates=updates, po_number="PO-TEST")
    assert res.verdict == verdict
    assert sorted(m.kind for m in res.mismatches) == sorted(kinds)
    assert [m.id for m in res.mismatches] == [f"M{i}" for i in range(1, len(kinds) + 1)]
    if note is not None:
        assert any(note in n for n in res.notes), res.notes


@pytest.mark.parametrize(
    ("delivery", "severity", "days"),
    [
        pytest.param(date(2026, 3, 5), "medium", 3, id="3_days_medium"),
        pytest.param(date(2026, 3, 15), "medium", 13, id="13_days_medium"),
        pytest.param(date(2026, 3, 16), "high", 14, id="14_days_high"),
    ],
)
def test_late_date_severity(delivery: date, severity: str, days: int) -> None:
    res = check_confirmation([_with(A, delivery_date=delivery), B], PO)
    (m,) = res.mismatches
    assert (m.kind, m.severity, m.days_late, m.po_line_no) == ("date", severity, days, (1,))


@pytest.mark.parametrize(
    ("price", "severity", "impact"),
    [
        pytest.param(2.10, "high", 10.0, id="small_gap_high"),
        pytest.param(7.00, "critical", 500.0, id="500_eur_critical"),
    ],
)
def test_higher_price_severity(price: float, severity: str, impact: float) -> None:
    res = check_confirmation([_with(A, unit_price=price), B], PO)
    (m,) = res.mismatches
    assert (m.kind, m.severity, m.impact_eur) == ("price", severity, impact)


def test_thresholds_come_from_config() -> None:
    cfg = ConfirmationConfig(date_high_days=3, price_tolerance=0.2)
    res = check_confirmation(
        [_with(A, delivery_date=date(2026, 3, 5), unit_price=2.10), B], PO, cfg=cfg
    )
    (m,) = res.mismatches
    assert (m.kind, m.severity) == ("date", "high")


def test_split_check_sums_quantities() -> None:
    res = check_confirmation([_with(A, quantity=60), _with(A, quantity=40), B], PO)
    qty = [c for c in res.checks if c.po_line == "PO line 1" and c.field == "Quantity"]
    assert len(qty) == 1
    assert (qty[0].status, qty[0].confirmed_value) == ("ok", "100 (split over 2 deliveries)")
    # one date check per delivery
    dates = [c for c in res.checks if c.po_line == "PO line 1" and c.field == "Delivery date"]
    assert [c.conf_index for c in dates] == [0, 1]


@pytest.mark.parametrize(
    ("line", "field", "status"),
    [
        pytest.param(_with(A, quantity=None), "Quantity", "unknown", id="hidden_qty"),
        pytest.param(_with(A, unit_price=0), "Unit price", "unknown", id="hidden_price"),
        pytest.param(_with(A, delivery_date=None), "Delivery date", "unknown", id="no_date"),
        pytest.param(_with(A, unit_price=1.5), "Unit price", "info", id="lower_price"),
        pytest.param(_with(A, unit_price=2.5), "Unit price", "mismatch", id="higher_price"),
        pytest.param(A, "Delivery date", "ok", id="on_time"),
    ],
)
def test_check_status(line: ConfirmationLine, field: str, status: str) -> None:
    res = check_confirmation([line, B], PO)
    (c,) = [c for c in res.checks if c.po_line == "PO line 1" and c.field == field]
    assert c.status == status


def test_wrong_item_names_the_po_line() -> None:
    wrong = ConfirmationLine("KZ-999", "S-99", "spare", 50, 9.0, None, D2)
    (m,) = check_confirmation([A, wrong], PO).mismatches
    assert (m.kind, m.po_line_no, m.po_value, m.confirmed_value, m.conf_index) == (
        "wrong_item",
        (2,),
        "KB-200",
        "KZ-999",
        1,
    )


def test_same_slip_on_two_lines_is_merged() -> None:
    po = (PO[0], replace(PO[1], d_original=D1))
    late = date(2026, 3, 6)
    res = check_confirmation([_with(A, delivery_date=late), _with(B, delivery_date=late)], po)
    (m,) = res.mismatches
    assert (m.kind, m.po_line_no, m.title) == ("date", (1, 2), "2 lines are 4 days late")


def test_same_price_gap_on_two_lines_is_merged_and_summed() -> None:
    po = (PO[0], replace(PO[1], unit_price=2.0, discount_pct=None))
    res = check_confirmation(
        [_with(A, unit_price=2.5), _with(B, unit_price=2.5, discount_pct=None)], po
    )
    (m,) = res.mismatches
    assert (m.kind, m.po_line_no, m.impact_eur) == ("price", (1, 2), 75.0)


def test_mismatches_sorted_by_severity_then_kind() -> None:
    lines = [_with(A, quantity=90, delivery_date=date(2026, 3, 4))]
    res = check_confirmation(lines, PO)
    assert [(m.id, m.kind) for m in res.mismatches] == [
        ("M1", "quantity"),
        ("M2", "missing_line"),
        ("M3", "date"),
    ]
    assert res.severity == "high"


def test_reversed_delivery_order_is_a_note() -> None:
    # line 2 is needed first (28 Feb) but comes after line 1 (27 vs 26 Feb); both are early
    lines = [_with(A, delivery_date=date(2026, 2, 26)), _with(B, delivery_date=date(2026, 2, 27))]
    po = (PO[0], replace(PO[1], d_original=date(2026, 2, 28)))
    res = check_confirmation(lines, po)
    assert res.verdict == "matched"
    assert any("reversed" in n for n in res.notes)


def test_totals() -> None:
    res = check_confirmation([A, B], PO)
    t = res.totals
    assert (t.po_value, t.confirmed_value, t.difference, t.has_prices, t.complete) == (
        650.0,
        650.0,
        0.0,
        True,
        True,
    )
    hidden = check_confirmation([_with(A, quantity=None), B], PO).totals
    assert hidden.complete is False


def test_email_update_records_the_pdf_value_and_quote() -> None:
    upd = EmailUpdate("delivery_date", "23/03/2026", "KA-100", 100, "quote-5")
    lines, notes = apply_email_updates([A, B], [upd])
    assert notes == []
    assert lines[0].delivery_date == date(2026, 3, 23)
    assert lines[0].pdf_values == (("delivery_date", "02/03/2026"),)
    assert lines[0].email_quotes == ("quote-5",)
    assert lines[1] == B
    res = check_confirmation([A, B], PO, email_updates=[upd])
    (m,) = res.mismatches
    assert (m.kind, m.quote) == ("date", "quote-5")
    assert m.detail.endswith("(from the email).")


def test_email_update_quantity_narrows_the_line() -> None:
    lines = [_with(A, quantity=60), _with(A, quantity=40)]
    upd = EmailUpdate("delivery_date", "2026-03-04", "KA-100", 40, "quote-6")
    out, notes = apply_email_updates(lines, [upd])
    assert notes == []
    assert [ln.delivery_date for ln in out] == [D1, date(2026, 3, 4)]


def test_verify_notes_are_kept() -> None:
    res = check_confirmation([A, B], PO, verify_notes=["note-from-verify"])
    assert res.notes[0] == "note-from-verify"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.234,56", 1234.56),
        ("12,5", 12.5),
        ("€ 3.10", 3.1),
        ("7", 7.0),
        ("", None),
        ("n/a", None),
    ],
)
def test_to_float(text: str, expected: float | None) -> None:
    assert to_float(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-03-02", D1),
        ("02/03/2026", D1),
        ("02.03.2026", D1),
        ("02-03-2026", D1),
        ("next week", None),
        ("", None),
    ],
)
def test_parse_date(text: str, expected: date | None) -> None:
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [("*ka-100/1 ", "KA-100"), ("X77_05", "X77"), ("AB 12", "AB12"), (None, "")],
)
def test_base_code(code: str | None, expected: str) -> None:
    assert base_code(code) == expected
