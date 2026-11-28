"""Order-confirmation verification against the PDF text layer
(`steps/s02_delay_event/confirmation_verify.py`, issue #53), table-driven.

The document text below is invented; no real PDF is read."""

from dataclasses import replace
from datetime import date

import pytest

from steps.s02_delay_event.confirmation_verify import (
    NO_TEXT_NOTE,
    VerifyConfig,
    date_found,
    number_pattern,
    verify_confirmation,
)
from steps.s03_po_line.confirmation_check import (
    ConfirmationLine,
    PoConfirmLine,
    check_confirmation,
)

TEXT = """ORDER CONFIRMATION no. 4711 of 10/02/2026
Pos  Code    Description        Qty     Price    Delivery
1    S-77    Valve body         1.200   2,50     02/03/2026
     Vs.Codice: N900001B
2    S-88    Gasket             50      0,40     09/03/2026
     your code N900002C
3    S-99    Spring             8       1,25     16/03/2026
Total amount payable as agreed
"""

L1 = ConfirmationLine("N900001B", "S-77", "valve body", 1200, 2.5, None, date(2026, 3, 2))
L2 = ConfirmationLine("N900002C", "S-88", "gasket", 50, 0.4, None, date(2026, 3, 9))
L3 = ConfirmationLine("N900003D", "S-99", "spring", 8, 1.25, None, date(2026, 3, 16))


@pytest.mark.parametrize(
    ("line_index", "changes", "cleared_fields"),
    [
        pytest.param(0, {}, (), id="all_found_thousands_dot_and_comma"),
        pytest.param(0, {"quantity": 1300}, ("quantity",), id="invented_quantity"),
        pytest.param(0, {"unit_price": 0.4}, ("unit_price",), id="price_of_another_row"),
        pytest.param(1, {"unit_price": 2.5}, ("unit_price",), id="price_of_the_row_above"),
        pytest.param(
            0, {"delivery_date": date(2026, 3, 9)}, ("delivery_date",), id="date_of_another_row"
        ),
        pytest.param(
            2,
            {"quantity": 9, "delivery_date": date(2026, 4, 1)},
            ("quantity", "delivery_date"),
            id="two_values_invented",
        ),
        pytest.param(0, {"quantity": None, "unit_price": 0}, (), id="blank_values_not_checked"),
    ],
)
def test_values_in_their_own_row(
    line_index: int, changes: dict[str, object], cleared_fields: tuple[str, ...]
) -> None:
    lines = [L1, L2, L3]
    lines[line_index] = replace(lines[line_index], **changes)
    out, report = verify_confirmation(lines, TEXT)
    assert report.text_layer is True
    assert out[line_index].unverified == cleared_fields
    assert len(report.cleared) == len(cleared_fields)
    for f in cleared_fields:
        assert getattr(out[line_index], f) is None
    others = [o for i, o in enumerate(out) if i != line_index]
    assert others == [ln for i, ln in enumerate(lines) if i != line_index]


@pytest.mark.parametrize(
    ("customer_code", "supplier_code", "expected"),
    [
        pytest.param("", "S-77", "N900001B", id="missing_code_from_label"),
        pytest.param("S-77", "S-77", "N900001B", id="copied_from_supplier_column"),
        pytest.param("N999999Z", "S-77", "N900001B", id="code_not_in_document"),
        pytest.param("N900001B", "S-77", "N900001B", id="code_in_document_kept"),
    ],
)
def test_innova_code_repair_from_label(
    customer_code: str, supplier_code: str, expected: str
) -> None:
    line = replace(L1, customer_item_code=customer_code, supplier_item_code=supplier_code)
    out, report = verify_confirmation([line, L2, L3], TEXT)
    assert out[0].customer_item_code == expected
    assert len(report.repaired) == (0 if customer_code == expected else 1)


def test_innova_code_repair_from_code_shape() -> None:
    line = replace(L2, customer_item_code="")
    out, report = verify_confirmation([L1, line, L3], TEXT)
    assert out[1].customer_item_code == "N900002C"
    assert len(report.repaired) == 1


def test_no_repair_when_the_row_prints_no_code() -> None:
    line = replace(L3, customer_item_code="")
    out, report = verify_confirmation([L1, L2, line], TEXT)
    assert out[2].customer_item_code == ""
    assert report.repaired == ()


@pytest.mark.parametrize(
    "text",
    [pytest.param("", id="empty"), pytest.param("  page 1  \n\n", id="scanned_page_numbers")],
)
def test_no_text_layer(text: str) -> None:
    lines = [replace(L1, quantity=9999)]
    out, report = verify_confirmation(lines, text)
    assert out == lines
    assert (report.text_layer, report.checked, report.notes) == (False, 0, (NO_TEXT_NOTE,))


def test_min_text_from_config() -> None:
    _, report = verify_confirmation([L1], TEXT, cfg=VerifyConfig(min_text_chars=10_000))
    assert report.text_layer is False


def test_value_found_in_the_layout_text_only() -> None:
    content_order = TEXT.replace("1.200", "")
    layout_order = "1  S-77  Valve body  1200  2,50  02/03/2026\n"
    out, report = verify_confirmation([L1, L2, L3], content_order, layout_order)
    assert out[0].quantity == 1200
    assert report.cleared == ()


def test_row_not_found_checks_the_whole_text() -> None:
    line = ConfirmationLine("", "", "spring", 8, 1.25, None, date(2026, 3, 16))
    out, report = verify_confirmation([line], TEXT)
    assert out[0] == line
    assert report.checked == 3


def test_report_counts_and_notes() -> None:
    _, report = verify_confirmation([replace(L1, quantity=1300), L2, L3], TEXT)
    assert report.checked == 9
    assert len(report.notes) == 1
    assert report.notes[0].startswith("1 value(s) read by the model are not in the PDF text")


def test_cleared_value_is_not_checked_downstream() -> None:
    """A guessed quantity is cleared here, so the check reports it as not readable."""
    lines, report = verify_confirmation([replace(L1, quantity=1300)], TEXT)
    po = (PoConfirmLine(1, "N900001B", 1200, 2.5, None, date(2026, 3, 2)),)
    res = check_confirmation(lines, po, verify_notes=report.notes)
    assert res.verdict == "to_check"  # the quantity was not compared: never "matched"
    (quantity,) = [c for c in res.checks if c.field == "Quantity"]
    assert (quantity.status, quantity.confirmed_value) == ("unknown", "not in the PDF text")
    assert any("Quantity not readable" in n for n in res.notes)
    assert res.notes[0] == report.notes[0]


@pytest.mark.parametrize(
    ("value", "text", "found"),
    [
        (1200, "qty 1.200 pcs", True),
        (1200, "qty 1200,00 pcs", True),
        (1200, "qty 11200 pcs", False),
        (1200, "qty 1.2000", False),
        (2.5, "price 2,50 EUR", True),
        (2.5, "price 2.5", True),
        (2.5, "16/07/202,50000", True),  # a value glued to the date before it
        (2.5, "price 2,55", False),
        (50, "50", True),
        (50, "0,50", False),
    ],
)
def test_number_pattern(value: float, text: str, found: bool) -> None:
    assert bool(number_pattern(value).search(text)) is found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("02/03/2026", True),
        ("02/03/26", True),
        ("02.03.2026", True),
        ("02-03-2026", True),
        ("2/3/2026", True),
        ("2026-03-02", True),
        ("03/02/2026", False),
    ],
)
def test_date_found(text: str, found: bool) -> None:
    assert date_found(date(2026, 3, 2), text) is found
