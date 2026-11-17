"""normalize.py: numbers, dates, order references and units (synthetic values only)."""

from datetime import date
from decimal import Decimal

import pytest

from steps.confirmations.normalize import (
    DateKind,
    Style,
    date_kind_from_label,
    is_innova_item,
    normalize_unit,
    number_style,
    parse_date,
    parse_number,
    parse_order_ref,
    ref_label_kind,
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
        # step 2 cases: unchanged (year None)
        ("8036", ("8036", "", None, None)),
        ("473/C", ("473", "C", None, None)),
        ("473/C from 27.10.2025", ("473", "C", date(2025, 10, 27), None)),
        ("8477 del 14/11/2025", ("8477", "", date(2025, 11, 14), None)),
        ("Vs. riferimento 8955 del 05/11/2025", ("8955", "", date(2025, 11, 5), None)),
        ("ord 412/c", ("412", "C", None, None)),
        # a year next to "/": 4 digits from 2000 to 2099
        ("2025/8036", ("8036", "", None, 2025)),
        ("O 2025/8036", ("8036", "", None, 2025)),
        ("8036/2025", ("8036", "", None, 2025)),
        ("8036 / 2026", ("8036", "", None, 2026)),
        ("O 2025/8036 del 14/11/2025", ("8036", "", date(2025, 11, 14), 2025)),
        ("1999/8036", None),  # not a year we accept, not a letter series
        # step 2c: letters glued before the number = a supplier code, not a reference
        ("KVR418273", None),
        ("XY55120", None),
        ("KVR418273 del 14/11/2025", None),
        ("473 / C", ("473", "C", None, None)),
        ("Ord. n. 8036", ("8036", "", None, None)),
        ("Rif. 7342", ("7342", "", None, None)),
        ("abc", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_order_ref(
    text: str | None, expected: tuple[str, str, date | None, int | None] | None
) -> None:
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


@pytest.mark.parametrize(
    ("text", "innova"),
    [
        ("N999001A", True),
        ("N999001A123", True),
        (" n999001a123 ", True),  # trimmed and upper-cased before the check
        ("1234N999001A", True),
        ("1234N999001A123", True),
        ("N999001", False),
        ("N999001AB", False),
        ("N999001A12", False),
        ("4471230011XK02", False),
        ("VT-0042", False),
        ("", False),
        (None, False),
    ],
)
def test_is_innova_item(text: str | None, innova: bool) -> None:
    assert is_innova_item(text) is innova


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("DataEvasPrev", "ship"),
        ("Dt.Cons.", "delivery"),
        ("Dt.Cons / Conf. Rich.", "delivery"),
        ("Dispatch Date", "ship"),
        ("Data consegna", "delivery"),
        ("Data spedizione", "ship"),
        ("Ship date", "ship"),
        ("Delivery date", "delivery"),
        ("Arrival", "delivery"),
        ("Liefertermin", "delivery"),
        ("Versanddatum", "ship"),
        ("Data partenza", "ship"),
        ("Resa", "delivery"),
        ("Data spedizione / consegna", None),  # both kinds: the label says nothing
        ("Data", None),
        ("", None),
        (None, None),
    ],
)
def test_date_kind_from_label(label: str | None, kind: DateKind | None) -> None:
    assert date_kind_from_label(label) == kind


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Vs. riferimento", "customer"),
        ("VS RIF.", "customer"),
        ("Vostro ordine n.", "customer"),
        ("Riferimenti", "customer"),
        ("Your ref.", "customer"),  # not "our ref"
        ("P.O. / PO", "customer"),
        ("Customer order", "customer"),
        ("Offerta", "supplier"),
        ("Our ref.", "supplier"),
        ("Ns. conferma", "supplier"),
        ("Codice cliente", "supplier"),
        ("Posizione", None),  # "po" only as a whole word
        ("Vs. ordine / Ns. offerta", None),  # both
        ("Commessa", None),
        ("  ", None),
        (None, None),
    ],
)
def test_ref_label_kind(label: str | None, kind: str | None) -> None:
    assert ref_label_kind(label) == kind
