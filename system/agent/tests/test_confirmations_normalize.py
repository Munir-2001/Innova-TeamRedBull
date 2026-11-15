"""normalize.py: numbers, dates, order references and units (synthetic values only)."""

from datetime import date
from decimal import Decimal

import pytest

from steps.confirmations.normalize import (
    Style,
    normalize_unit,
    number_style,
    parse_date,
    parse_number,
    parse_order_ref,
)

EMAIL_DATE = date(2025, 11, 20)


@pytest.mark.parametrize(
    ("text", "style", "value", "flag"),
    [
        ("7,90000", None, "7.90000", "ok"),
        ("22.50", None, "22.50", "ok"),
        ("1.234,56", None, "1234.56", "ok"),
        ("1,234.56", None, "1234.56", "ok"),
        ("1 234,5", None, "1234.5", "ok"),
        ("60", None, "60", "ok"),
        ("0,0", None, "0.0", "ok"),
        ("0,500", None, "0.500", "ok"),  # a leading 0 is never a thousands group
        ("1.234.567", None, "1234567", "ok"),  # repeated separator: thousands
        ("-3,5", None, "-3.5", "ok"),
        ("€ 12,50", None, "12.50", "ok"),
        ("10%", None, "10", "ok"),
        ("1.234", None, None, "ambiguous"),
        ("1,234", None, None, "ambiguous"),
        ("1.234", "it", "1234", "ok"),
        ("1.234", "en", "1.234", "ok"),
        ("1,234", "it", "1.234", "ok"),
        ("1,234", "en", "1234", "ok"),
        ("abc", None, None, "unparsed"),
        ("10+5", None, None, "unparsed"),
        ("1,2,3.4.5", None, None, "unparsed"),
        ("", None, None, "missing"),
        (None, None, None, "missing"),
    ],
)
def test_parse_number(text: str | None, style: Style | None, value: str | None, flag: str) -> None:
    assert parse_number(text, style) == (Decimal(value) if value else None, flag)


@pytest.mark.parametrize(
    ("texts", "style"),
    [
        (["7,9000", "60", None], "it"),
        (["22.50", "250"], "en"),
        (["1.234,56", "1.000"], "it"),
        (["1,234.56"], "en"),
        (["1.000", "60"], None),  # only ambiguous numbers
        (["7,90", "22.50"], None),  # the document disagrees with itself
        ([], None),
    ],
)
def test_number_style(texts: list[str | None], style: Style | None) -> None:
    assert number_style(texts) == style


@pytest.mark.parametrize(
    ("text", "value", "flag"),
    [
        ("24/11/2025", date(2025, 11, 24), "ok"),
        ("12.11.2025", date(2025, 11, 12), "ok"),
        ("02-12-25", date(2025, 12, 2), "ok"),
        ("8477 del 14/11/2025", date(2025, 11, 14), "ok"),
        ("2025-12-01", date(2025, 12, 1), "ok"),
        ("24/11/2025 28/11/2025", None, "ambiguous"),
        ("sett. 48", None, "unparsed"),  # week numbers: not a calendar date
        ("da definire", None, "unparsed"),
        ("  ", None, "missing"),
        (None, None, "missing"),
    ],
)
def test_parse_date(text: str | None, value: date | None, flag: str) -> None:
    assert parse_date(text, EMAIL_DATE) == (value, flag)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8036", ("8036", "", None)),
        ("473/C", ("473", "C", None)),
        ("473/C from 27.10.2025", ("473", "C", date(2025, 10, 27))),
        ("8477 del 14/11/2025", ("8477", "", date(2025, 11, 14))),
        ("Vs. riferimento 8955 del 05/11/2025", ("8955", "", date(2025, 11, 5))),
        ("ord 412/c", ("412", "C", None)),
        ("abc", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_order_ref(text: str | None, expected: tuple[str, str, date | None] | None) -> None:
    assert parse_order_ref(text) == expected


@pytest.mark.parametrize(
    ("text", "unit"),
    [
        ("PZ", "NR"),
        (" pcs ", "NR"),
        ("Nr", "NR"),
        ("N.", "NR"),
        ("pezzi", "NR"),
        ("kg", "KG"),
        ("MT", "MT"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_unit(text: str | None, unit: str | None) -> None:
    assert normalize_unit(text) == unit
