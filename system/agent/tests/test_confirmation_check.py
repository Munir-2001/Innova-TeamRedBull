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
    net_unit_price,
    parse_date,
    to_float,
)

D1 = date(2026, 3, 2)
D2 = date(2026, 3, 9)

PO = (
    PoConfirmLine(1, "KA-100", 100, 2.00, None, D1, supplier_item_code="S-77"),
    # gross 10.00 less 10% = net 9.00; the line totals (450.00) are what says the prices are gross
    PoConfirmLine(2, "KB-200", 50, 10.00, 10.0, D2, line_value=450.0),
)
A = ConfirmationLine("KA-100", "S-77", "valve", 100, 2.00, None, D1)
B = ConfirmationLine("KB-200", "", "gasket", 50, 10.00, 10.0, D2, line_amount=450.0)
# a descriptive PO line: Innova's placeholder item, no article code
DESC = PoConfirmLine(10, "D", 1, 50.00, None, D1)
SETUP = ConfirmationLine("", "S-88", "tooling set-up", 1, 50.00, None, D1)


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
        "to_check",
        [],
        "Quantity not readable",
    ),
    (
        "zero_quantity_is_hidden",
        [_with(A, quantity=0), B],
        PO,
        [],
        "to_check",
        [],
        "Quantity not readable",
    ),
    ("hidden_price", [_with(A, unit_price=None), B], PO, [], "to_check", [], None),
    ("hidden_date", [_with(A, delivery_date=None), B], PO, [], "to_check", [], None),
    ("lower_price_is_a_note", [_with(A, unit_price=1.90), B], PO, [], "matched", [], "LOWER price"),
    ("higher_price", [_with(A, unit_price=2.10), B], PO, [], "mismatch", ["price"], None),
    (
        "no_price_on_po",
        [A, B],
        (replace(PO[0], unit_price=None), PO[1]),
        [],
        "to_check",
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
    # a PO item code printed inside a code field ("<supplier code> / <PO item>")
    (
        "po_item_inside_supplier_code",
        [_with(A, customer_item_code="", supplier_item_code="S-55 / KA-100"), B],
        PO,
        [],
        "matched",
        [],
        None,
    ),
    (
        "po_item_as_supplier_code",
        [_with(A, customer_item_code="", supplier_item_code="ka-100"), B],
        PO,
        [],
        "matched",
        [],
        None,
    ),
    # descriptive PO lines (placeholder item "D")
    (
        "descriptive_line_not_confirmed",
        [A],
        (PO[0], DESC),
        [],
        "to_check",
        [],
        "descriptive line",
    ),
    (
        "descriptive_line_paired_with_the_only_unmatched_line",
        [A, SETUP],
        (PO[0], DESC),
        [],
        "matched",
        [],
        "paired with the only",
    ),
    (
        "descriptive_line_paired_and_compared",
        [A, _with(SETUP, unit_price=60.0)],
        (PO[0], DESC),
        [],
        "mismatch",
        ["price"],
        None,
    ),
    # a coded PO line is left: the unmatched line is not given to the descriptive line, and the
    # descriptive line (same quantity as the unmatched line) is never a wrong item
    (
        "descriptive_line_never_wrong_item",
        [A, ConfirmationLine("KZ-999", "S-99", "spare", 1, 50.0, None, D1)],
        (*PO, DESC),
        [],
        "mismatch",
        ["extra_line", "missing_line"],
        "descriptive line",
    ),
    # dates late only by our assumptions
    (
        "ship_on_requested_date_arrival_estimated_later",
        [_with(A, ship_date=D1, delivery_date=date(2026, 3, 5)), B],
        PO,
        [],
        "to_check",
        [],
        "assumed transit time",
    ),
    (
        "ship_after_requested_date_is_late",
        [_with(A, ship_date=date(2026, 3, 3), delivery_date=date(2026, 3, 6)), B],
        PO,
        [],
        "mismatch",
        ["date"],
        None,
    ),
    (
        "on_time_for_a_later_requested_date_quoted",
        [_with(A, delivery_date=date(2026, 3, 20), requested_date=date(2026, 3, 25)), B],
        PO,
        [],
        "to_check",
        [],
        "probably re-dated",
    ),
    (
        "late_for_the_quoted_requested_date_too",
        [_with(A, delivery_date=date(2026, 3, 30), requested_date=date(2026, 3, 25)), B],
        PO,
        [],
        "mismatch",
        ["date"],
        None,
    ),
    (
        "quoted_requested_date_not_later_is_ignored",
        [_with(A, delivery_date=date(2026, 3, 5), requested_date=D1), B],
        PO,
        [],
        "mismatch",
        ["date"],
        None,
    ),
    (
        "ship_date_does_not_excuse_an_email_date",
        [_with(A, ship_date=D1, delivery_date=date(2026, 3, 5)), B],
        PO,
        [EmailUpdate("delivery_date", "2026-03-30", "KA-100", 100, "quote-5")],
        "mismatch",
        ["date"],
        None,
    ),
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


BLANK = ConfirmationLine("KA-100", "S-77", "valve")
EXTRA = ConfirmationLine("KZ-999", "S-99", "spare", 7, 1.0, None, D1)


@pytest.mark.parametrize(
    ("lines", "po", "verdict", "n_ok", "n_unknown"),
    [
        pytest.param([], (), "not_checked", 0, 0, id="no_lines_no_po_lines"),
        pytest.param([BLANK], PO[:1], "not_checked", 0, 3, id="all_values_blank"),
        pytest.param([_with(BLANK, quantity=100)], PO[:1], "to_check", 1, 2, id="only_quantity_ok"),
        pytest.param(
            [_with(BLANK, unit_price=1.90)], PO[:1], "to_check", 0, 2, id="only_lower_price"
        ),
        pytest.param([BLANK, EXTRA], PO[:1], "mismatch", 0, 3, id="all_blank_and_an_extra_line"),
        pytest.param([A, B], None, "mismatch", 0, 0, id="po_not_found"),
    ],
)
def test_verdict(
    lines: list[ConfirmationLine],
    po: tuple[PoConfirmLine, ...] | None,
    verdict: str,
    n_ok: int,
    n_unknown: int,
) -> None:
    res = check_confirmation(lines, po, po_number="PO-TEST")
    assert (res.verdict, res.n_ok, res.n_unknown) == (verdict, n_ok, n_unknown)
    assert res.n_ok == sum(c.status == "ok" for c in res.checks)
    assert res.n_unknown == sum(c.status == "unknown" for c in res.checks)


@pytest.mark.parametrize(
    ("line", "verdict"),
    [
        pytest.param(_with(BLANK, delivery_date=D1), "not_checked", id="only_a_confirmed_date"),
        pytest.param(A, "to_check", id="quantity_and_price_ok"),
    ],
)
def test_po_line_without_a_date_gives_an_unknown_date_check(
    line: ConfirmationLine, verdict: str
) -> None:
    res = check_confirmation([line], (replace(PO[0], d_original=None),))
    (c,) = [c for c in res.checks if c.field == "Delivery date"]
    assert (c.status, c.po_value, c.confirmed_value) == ("unknown", "no date on PO", "02/03/2026")
    assert res.verdict == verdict


@pytest.mark.parametrize("text_verified", [True, False])
def test_text_verified_is_carried_and_does_not_change_the_verdict(text_verified: bool) -> None:
    res = check_confirmation([A, B], PO, text_verified=text_verified)
    assert (res.verdict, res.text_verified) == ("matched", text_verified)


def test_text_verified_defaults_to_true() -> None:
    assert check_confirmation([A, B], PO).text_verified is True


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
    po = (PO[0], replace(PO[1], unit_price=2.0, discount_pct=None, line_value=None))
    res = check_confirmation(
        [_with(A, unit_price=2.5), _with(B, unit_price=2.5, discount_pct=None, line_amount=None)],
        po,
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


NO_VALUE = (PO[0], replace(PO[1], line_value=None))


@pytest.mark.parametrize(
    ("lines", "po", "po_value", "confirmed_value", "complete"),
    [
        pytest.param([A, B], PO, 650.0, 650.0, True, id="exact"),
        pytest.param([_with(A, quantity=None), B], PO, 650.0, 450.0, False, id="hidden_quantity"),
        # a net price printed next to its discount column is not discounted again
        pytest.param([A, _with(B, unit_price=9.0)], PO, 650.0, 650.0, True, id="net_with_discount"),
        pytest.param(
            [A, _with(B, line_amount=None)], PO, 650.0, 200.0, False, id="confirmed_basis_unknown"
        ),
        pytest.param(
            [A, _with(B, line_amount=470.0)], PO, 650.0, 200.0, False, id="confirmed_inconsistent"
        ),
        pytest.param([A, B], NO_VALUE, 200.0, 650.0, False, id="po_basis_unknown"),
    ],
)
def test_totals(
    lines: list[ConfirmationLine],
    po: tuple[PoConfirmLine, ...],
    po_value: float,
    confirmed_value: float,
    complete: bool,
) -> None:
    t = check_confirmation(lines, po).totals
    assert (t.po_value, t.confirmed_value, t.difference, t.has_prices, t.complete) == (
        po_value,
        confirmed_value,
        confirmed_value - po_value,
        True,
        complete,
    )


@pytest.mark.parametrize(
    ("price", "discount", "amount", "qty", "net", "basis"),
    [
        pytest.param(10.0, 10.0, 450.0, 50, 9.0, "gross", id="gross_price_and_discount"),
        # the bug: a net price printed with the discount column was discounted a second time
        pytest.param(9.0, 10.0, 450.0, 50, 9.0, "net", id="net_price_with_discount_column"),
        pytest.param(9.0, None, 450.0, 50, 9.0, "net", id="net_price_no_discount"),
        pytest.param(10.0, None, None, 50, 10.0, "no_discount", id="no_discount_no_amount"),
        pytest.param(10.0, 0.0, None, 50, 10.0, "no_discount", id="zero_discount_no_amount"),
        pytest.param(10.0, 10.0, None, 50, None, "unknown", id="discount_no_amount"),
        pytest.param(10.0, 10.0, 470.0, 50, None, "inconsistent", id="amount_fits_neither"),
        pytest.param(10.0, None, 470.0, 50, None, "inconsistent", id="amount_differs_no_discount"),
        pytest.param(10.0, None, 450.0, 0, 10.0, "no_discount", id="quantity_zero"),
        pytest.param(10.0, 10.0, 450.0, None, None, "unknown", id="quantity_blank_and_discount"),
        pytest.param(10.0, None, 0.0, 50, 10.0, "no_discount", id="amount_zero_is_blank"),
        pytest.param(10.0, 10.0, 0.0, 50, None, "unknown", id="amount_zero_and_discount"),
        pytest.param(1.0, None, 3.01, 3, 1.0, "net", id="one_cent_off"),
        pytest.param(0.5, None, 1.01, 2, 0.5, "net", id="one_cent_off_inexact_in_binary"),
        pytest.param(1.0, None, 3.011, 3, None, "inconsistent", id="just_over_one_cent"),
        pytest.param(100.0, None, 100_050.0, 1000, 100.0, "net", id="relative_tolerance_at_limit"),
        pytest.param(100.0, None, 100_051.0, 1000, None, "inconsistent", id="relative_just_over"),
        pytest.param(None, 10.0, 450.0, 50, None, "no_price", id="no_price"),
    ],
)
def test_net_unit_price(
    price: float | None,
    discount: float | None,
    amount: float | None,
    qty: float | None,
    net: float | None,
    basis: str,
) -> None:
    got, got_basis = net_unit_price(price, discount, amount, qty, ConfirmationConfig())
    assert got_basis == basis
    assert got == (None if net is None else pytest.approx(net))


@pytest.mark.parametrize(
    ("cfg", "basis"),
    [
        pytest.param(ConfirmationConfig(), "inconsistent", id="default"),
        pytest.param(ConfirmationConfig(amount_tolerance_abs=0.5), "net", id="absolute"),
        pytest.param(ConfirmationConfig(amount_tolerance_rel=0.05), "net", id="relative"),
    ],
)
def test_amount_tolerance_comes_from_config(cfg: ConfirmationConfig, basis: str) -> None:
    assert net_unit_price(1.0, None, 10.4, 10, cfg) == (1.0 if basis == "net" else None, basis)


ONLY_PRICE = ConfirmationLine("KB-200", "", "gasket", None, 10.00, 10.0, None, line_amount=450.0)


@pytest.mark.parametrize(
    ("line", "po_line", "status", "verdict", "impact", "note"),
    [
        # the bug: 9.00 net with the 10% column was read as 8.10, "lower than PO"
        pytest.param(
            _with(B, unit_price=9.0), PO[1], "ok", "matched", None, None, id="net_price_confirmed"
        ),
        pytest.param(
            B, replace(PO[1], unit_price=9.0), "ok", "matched", None, None, id="net_price_on_po"
        ),
        pytest.param(
            _with(B, unit_price=11.0, line_amount=495.0),
            PO[1],
            "mismatch",
            "mismatch",
            45.0,
            None,
            id="higher_gross_price",
        ),
        pytest.param(
            _with(B, unit_price=8.0, line_amount=400.0),
            PO[1],
            "info",
            "matched",
            None,
            "LOWER price",
            id="lower_net_price",
        ),
        pytest.param(
            _with(B, line_amount=None),
            PO[1],
            "unknown",
            "to_check",
            None,
            "PO line 2 (KB-200): the net price on the confirmation is not known (basis `unknown`",
            id="confirmed_basis_unknown",
        ),
        pytest.param(
            _with(B, unit_price=20.0, line_amount=None),
            PO[1],
            "unknown",
            "to_check",
            None,
            "the net price on the confirmation is not known (basis `unknown`",
            id="higher_price_with_unknown_basis_is_no_mismatch",
        ),
        pytest.param(
            _with(B, line_amount=470.0),
            PO[1],
            "unknown",
            "to_check",
            None,
            "the net price on the confirmation is not known (basis `inconsistent`",
            id="confirmed_inconsistent",
        ),
        pytest.param(
            B,
            replace(PO[1], line_value=None),
            "unknown",
            "to_check",
            None,
            "PO line 2 (KB-200): the net price on the PO is not known (basis `unknown`",
            id="po_basis_unknown",
        ),
        pytest.param(
            B,
            replace(PO[1], line_value=470.0),
            "unknown",
            "to_check",
            None,
            "the net price on the PO is not known (basis `inconsistent`",
            id="po_inconsistent",
        ),
        # the price is the only value on the line and its basis is not known: nothing compared
        pytest.param(
            ONLY_PRICE,
            PO[1],
            "unknown",
            "not_checked",
            None,
            "the net price on the confirmation is not known (basis `unknown`",
            id="only_a_price_with_unknown_basis",
        ),
    ],
)
def test_price_check_uses_the_basis(
    line: ConfirmationLine,
    po_line: PoConfirmLine,
    status: str,
    verdict: str,
    impact: float | None,
    note: str | None,
) -> None:
    res = check_confirmation([line], (po_line,))
    (c,) = [c for c in res.checks if c.field == "Unit price"]
    assert (c.status, res.verdict) == (status, verdict)
    assert [(m.kind, m.impact_eur) for m in res.mismatches] == (
        [("price", impact)] if impact is not None else []
    )
    if note is None:
        assert res.notes == ()
    else:
        assert len([n for n in res.notes if note in n]) == 1, res.notes
    if status == "unknown":
        assert "net price not known" in (c.po_value, c.confirmed_value)
        assert res.totals.complete is False


def test_po_price_without_a_discount_is_compared_as_it_is() -> None:
    # the export has no discount column and its line value is not used: the price as it is
    po = (PoConfirmLine(1, "KA-100", 100, 2.00, None, D1),)
    res = check_confirmation([_with(A, unit_price=2.10)], po)
    (m,) = res.mismatches
    assert (m.kind, m.impact_eur, m.po_value) == ("price", 10.0, "€2.00")


def test_basis_note_is_written_once_for_a_split_line() -> None:
    parts = [_with(B, quantity=30, line_amount=None), _with(B, quantity=20, line_amount=None)]
    res = check_confirmation(parts, (replace(PO[1], line_value=None),))
    assert [c.status for c in res.checks if c.field == "Unit price"] == ["unknown", "unknown"]
    assert len([n for n in res.notes if "on the confirmation is not known" in n]) == 1
    assert len([n for n in res.notes if "on the PO is not known" in n]) == 1


@pytest.mark.parametrize(
    ("line", "update", "status", "impact"),
    [
        # without the rule, 2.10 × 100 against the PDF's 200.00 would be "inconsistent"
        pytest.param(
            _with(A, line_amount=200.0), ("unit_price", "2,10"), "mismatch", 10.0, id="new_price"
        ),
        pytest.param(B, ("unit_price", "11"), "unknown", None, id="new_gross_or_net_price"),
        pytest.param(
            _with(A, line_amount=200.0), ("delivery_date", "2026-03-02"), "ok", None, id="new_date"
        ),
    ],
)
def test_pdf_amount_is_not_used_for_a_price_the_email_replaced(
    line: ConfirmationLine, update: tuple[str, str], status: str, impact: float | None
) -> None:
    po = tuple(pl for pl in PO if pl.item == line.customer_item_code)
    upd = EmailUpdate(update[0], update[1], line.customer_item_code, None, "quote-11")
    res = check_confirmation([line], po, email_updates=[upd])
    (c,) = [c for c in res.checks if c.field == "Unit price"]
    assert c.status == status
    assert [m.impact_eur for m in res.mismatches if m.kind == "price"] == (
        [impact] if impact is not None else []
    )
    assert not any("inconsistent" in n for n in res.notes)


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


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("delivery_date", "23/01"),
        ("delivery_date", "23/01/26"),
        ("delivery_date", "next week"),
        ("delivery_date", ""),
        ("unit_price", "n/a"),
        ("unit_price", ""),
        ("quantity", "some"),
    ],
)
def test_unreadable_email_update_keeps_the_pdf_value(field: str, value: str) -> None:
    upd = EmailUpdate(field, value, "KA-100", None, "quote-7")
    lines, notes = apply_email_updates([A, B], [upd, upd])
    assert lines[0] == replace(A, unread_updates=(field,))
    assert (lines[0].pdf_values, lines[0].email_quotes) == ((), ())
    assert lines[1] == B
    # one note per update; the field is recorded once
    assert (
        notes
        == ["Email update 'quote-7' has a value that could not be read; the PDF value is kept."] * 2
    )
    (single,) = apply_email_updates([A, B], [upd])[1]
    assert single == notes[0]


@pytest.mark.parametrize(
    ("field", "value", "expected", "pdf_value"),
    [
        ("delivery_date", "2026-03-23", date(2026, 3, 23), "02/03/2026"),
        ("unit_price", "2,50", 2.5, "2"),
        ("quantity", "80", 80.0, "100"),
    ],
)
def test_readable_email_update_still_applies(
    field: str, value: str, expected: object, pdf_value: str
) -> None:
    lines, notes = apply_email_updates([A, B], [EmailUpdate(field, value, "KA-100", None, "q-8")])
    assert notes == []
    assert getattr(lines[0], field) == expected
    assert lines[0].pdf_values == ((field, pdf_value),)
    assert lines[0].email_quotes == ("q-8",)
    assert lines[0].unread_updates == ()


UNREAD = "PDF value kept; email update not readable"


@pytest.mark.parametrize(
    ("line", "update", "check_field", "status", "remark", "verdict"),
    [
        # a would-be ok (or info) on the field becomes unknown: the verdict is to_check
        pytest.param(
            A,
            ("delivery_date", "23/01"),
            "Delivery date",
            "unknown",
            UNREAD,
            "to_check",
            id="on_time_date",
        ),
        pytest.param(
            A, ("unit_price", "n/a"), "Unit price", "unknown", UNREAD, "to_check", id="equal_price"
        ),
        pytest.param(
            A, ("quantity", "some"), "Quantity", "unknown", UNREAD, "to_check", id="equal_quantity"
        ),
        pytest.param(
            _with(A, unit_price=1.90),
            ("unit_price", "n/a"),
            "Unit price",
            "unknown",
            UNREAD,
            "to_check",
            id="lower_price_is_not_reported",
        ),
        pytest.param(
            _with(A, delivery_date=date(2026, 2, 25)),
            ("delivery_date", "next week"),
            "Delivery date",
            "unknown",
            UNREAD,
            "to_check",
            id="early_date_is_not_reported",
        ),
        # nothing else was compared: the verdict is not "matched"
        pytest.param(
            _with(BLANK, delivery_date=D1),
            ("delivery_date", "23/01"),
            "Delivery date",
            "unknown",
            UNREAD,
            "not_checked",
            id="only_the_date_and_its_update_unreadable",
        ),
        # a mismatch on the PDF value stays a mismatch
        pytest.param(
            _with(A, delivery_date=date(2026, 3, 5)),
            ("delivery_date", "23/01"),
            "Delivery date",
            "mismatch",
            "+3 days",
            "mismatch",
            id="already_late",
        ),
        pytest.param(
            _with(A, unit_price=2.10),
            ("unit_price", "n/a"),
            "Unit price",
            "mismatch",
            "+€0.10/pc",
            "mismatch",
            id="already_a_higher_price",
        ),
        pytest.param(
            _with(A, quantity=90),
            ("quantity", "some"),
            "Quantity",
            "mismatch",
            "-10 pcs",
            "mismatch",
            id="already_another_quantity",
        ),
    ],
)
def test_field_with_an_unreadable_update_is_never_ok(
    line: ConfirmationLine,
    update: tuple[str, str],
    check_field: str,
    status: str,
    remark: str,
    verdict: str,
) -> None:
    upd = EmailUpdate(update[0], update[1], "KA-100", None, "quote-9")
    res = check_confirmation([line], PO[:1], email_updates=[upd])
    (c,) = [c for c in res.checks if c.field == check_field]
    assert (c.status, c.delta) == (status, remark)
    assert res.verdict == verdict
    assert [n for n in res.notes if "could not be read" in n] == [
        "Email update 'quote-9' has a value that could not be read; the PDF value is kept."
    ]
    # nothing is concluded from a value the email may have replaced
    assert not any("LOWER price" in n or "earlier than requested" in n for n in res.notes)
    # the other fields of the line are checked as before
    others = {c.field: c.status for c in res.checks if c.field != check_field}
    plain = {c.field: c.status for c in check_confirmation([line], PO[:1]).checks}
    assert others == {f: s for f, s in plain.items() if f != check_field}


def test_split_quantity_with_an_unreadable_update_on_one_part() -> None:
    lines = [_with(A, quantity=60), _with(A, quantity=40)]
    upd = EmailUpdate("quantity", "some", "KA-100", 40, "quote-10")
    res = check_confirmation(lines, PO[:1], email_updates=[upd])
    (c,) = [c for c in res.checks if c.field == "Quantity"]
    assert (c.status, c.delta) == ("unknown", UNREAD)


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


# --- several PO lines of one item confirmed as one line (bridge question 1) ---------------------

TWO_OF_A = (
    PoConfirmLine(3, "KA-100", 10, 2.00, None, D1),
    PoConfirmLine(4, "KA-100", 36, 2.00, None, D2),
)


@pytest.mark.parametrize(
    ("qty", "verdict", "kinds"),
    [
        pytest.param(46, "matched", [], id="sum_confirmed"),
        pytest.param(40, "mismatch", ["quantity"], id="short_by_6_is_one_quantity_mismatch"),
    ],
)
def test_po_lines_of_one_item_confirmed_as_one_line_are_summed(
    qty: float, verdict: str, kinds: list[str]
) -> None:
    res = check_confirmation([_with(A, quantity=qty, delivery_date=D1)], TWO_OF_A)
    assert res.verdict == verdict
    assert [m.kind for m in res.mismatches] == kinds
    (check,) = [c for c in res.checks if c.field == "Quantity"]
    assert (check.po_line, check.po_value) == ("PO lines 3+4", "46")
    assert any("confirmed as one line" in n for n in res.notes)
    if kinds:
        assert (res.mismatches[0].po_line_no, res.mismatches[0].delta) == ((3, 4), "-6 pcs")


def test_summed_po_lines_compare_the_earliest_requested_date() -> None:
    res = check_confirmation([_with(A, quantity=46, delivery_date=D2)], TWO_OF_A)
    (m,) = res.mismatches
    assert (m.kind, m.days_late, m.po_line_no) == ("date", 7, (3, 4))


def test_summed_po_lines_with_different_prices_leave_the_price_unchecked() -> None:
    po = (TWO_OF_A[0], replace(TWO_OF_A[1], unit_price=2.20))
    res = check_confirmation([_with(A, quantity=46, delivery_date=D1)], po)
    (price,) = [c for c in res.checks if c.field == "Unit price"]
    assert price.status == "unknown"
    assert any("different prices" in n for n in res.notes)
    assert res.mismatches == ()


def test_an_exact_quantity_match_still_wins_over_summing() -> None:
    # 36 confirmed: PO line 4 is that line, PO line 3 is not confirmed
    res = check_confirmation([_with(A, quantity=36, delivery_date=D2)], TWO_OF_A)
    assert [(m.kind, m.po_line_no) for m in res.mismatches] == [("missing_line", (3,))]


# --- date tolerance (bridge question 2) ---------------------------------------------------------


@pytest.mark.parametrize(
    ("tolerance", "delivery", "verdict", "status", "days_late"),
    [
        pytest.param(0, date(2026, 3, 5), "mismatch", "mismatch", 3, id="off_by_default"),
        pytest.param(3, date(2026, 3, 5), "matched", "info", None, id="within_tolerance"),
        pytest.param(3, date(2026, 3, 6), "mismatch", "mismatch", 4, id="past_tolerance"),
        pytest.param(3, date(2026, 2, 27), "matched", "ok", None, id="early_is_unchanged"),
    ],
)
def test_date_tolerance(
    tolerance: int, delivery: date, verdict: str, status: str, days_late: int | None
) -> None:
    cfg = ConfirmationConfig(date_tolerance_days=tolerance)
    res = check_confirmation([_with(A, delivery_date=delivery), B], PO, cfg=cfg)
    assert res.verdict == verdict
    (check,) = [c for c in res.checks if c.po_line == "PO line 1" and c.field == "Delivery date"]
    assert check.status == status
    assert [m.days_late for m in res.mismatches if m.kind == "date"] == (
        [days_late] if days_late else []
    )
    assert any("within the 3-day tolerance" in n for n in res.notes) == (status == "info")


def test_date_tolerance_defaults_to_off() -> None:
    assert ConfirmationConfig().date_tolerance_days == 0


def test_tolerated_date_with_an_unreadable_email_update_is_unknown() -> None:
    cfg = ConfirmationConfig(date_tolerance_days=3)
    line = _with(A, delivery_date=date(2026, 3, 5), unread_updates=("delivery_date",))
    res = check_confirmation([line, B], PO, cfg=cfg)
    (check,) = [c for c in res.checks if c.po_line == "PO line 1" and c.field == "Delivery date"]
    assert check.status == "unknown"


# --- verdict safety: `matched` needs every key value compared ----------------------------------

NO_LINE_VALUE = replace(PO[0], line_value=None)


@pytest.mark.parametrize(
    ("line", "po_line", "updates", "verdict", "unknown_fields"),
    [
        pytest.param(A, PO[0], [], "matched", [], id="every_key_value_compared"),
        pytest.param(
            _with(A, quantity=None), PO[0], [], "to_check", ["Quantity"], id="no_quantity"
        ),
        pytest.param(
            _with(A, unit_price=None), PO[0], [], "to_check", ["Unit price"], id="no_price"
        ),
        pytest.param(
            _with(A, delivery_date=None), PO[0], [], "to_check", ["Delivery date"], id="no_date"
        ),
        pytest.param(
            _with(A, quantity=None, unit_price=None),
            PO[0],
            [],
            "to_check",
            ["Quantity", "Unit price"],
            id="no_quantity_no_price",
        ),
        pytest.param(
            _with(A, discount_pct=5.0, line_amount=None),
            PO[0],
            [],
            "to_check",
            ["Unit price"],
            id="net_price_not_known",
        ),
        pytest.param(
            A,
            PO[0],
            [EmailUpdate("delivery_date", "next week", "KA-100")],
            "to_check",
            ["Delivery date"],
            id="unreadable_email_update",
        ),
        pytest.param(
            A,
            replace(PO[0], d_original=None),
            [],
            "to_check",
            ["Delivery date"],
            id="no_date_on_po",
        ),
        pytest.param(
            A, replace(PO[0], unit_price=None), [], "to_check", ["Unit price"], id="no_price_on_po"
        ),
        # a real difference is shown even when another value is unknown
        pytest.param(
            _with(A, quantity=None, delivery_date=date(2026, 3, 20)),
            PO[0],
            [],
            "mismatch",
            ["Quantity"],
            id="mismatch_wins_over_unknown",
        ),
        # nothing at all compared
        pytest.param(
            _with(A, quantity=None, unit_price=None, delivery_date=None),
            PO[0],
            [],
            "not_checked",
            ["Quantity", "Unit price", "Delivery date"],
            id="nothing_compared",
        ),
        # a price neither document states is not a value to compare
        pytest.param(
            _with(A, unit_price=None),
            replace(PO[0], unit_price=None),
            [],
            "matched",
            [],
            id="no_price_anywhere",
        ),
    ],
)
def test_matched_needs_every_key_value(
    line: ConfirmationLine,
    po_line: PoConfirmLine,
    updates: list[EmailUpdate],
    verdict: str,
    unknown_fields: list[str],
) -> None:
    res = check_confirmation([line], (po_line,), email_updates=updates)
    assert res.verdict == verdict
    assert [c.field for c in res.checks if c.status == "unknown"] == unknown_fields
    if res.verdict == "matched":
        assert res.n_unknown == 0


@pytest.mark.parametrize(
    ("field", "check_field"),
    [("quantity", "Quantity"), ("unit_price", "Unit price"), ("delivery_date", "Delivery date")],
)
def test_a_value_not_in_the_pdf_text_is_named_and_never_matched(
    field: str, check_field: str
) -> None:
    line = _with(A, **{field: None}, unverified=(field,))
    res = check_confirmation([line], (PO[0],))
    (check,) = [c for c in res.checks if c.field == check_field]
    assert check.status == "unknown" and "not in the PDF text" in check.confirmed_value
    assert res.verdict == "to_check"
