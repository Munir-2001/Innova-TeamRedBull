"""confirmation_bridge: from a reader's reading to the confirmation check. Synthetic only: every
code, number, date and account is invented."""

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from innova_agent.config import Settings
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationReading,
    DateValue,
    NumberValue,
    OrderRef,
)
from steps.confirmations.read import ConfirmationLine as ReadLine
from steps.s03_po_line.confirmation_bridge import (
    ContractPoSource,
    DocumentCheck,
    ErpParquetPoSource,
    check_reading,
    combined_discount_pct,
    discount_scale_counts,
    to_check_line,
)
from steps.s03_po_line.confirmation_check import PoConfirmLine
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.contract import schema as cs
from steps.shared.engine.schema import EngineConfig

SHIP = EngineConfig().ship_days  # the reference's ship days (> 0), never a literal here
APP_SHIP = Settings.model_fields["confirmation_ship_days"].default  # CONFIRMATION_SHIP_DAYS (0)
SUP, OTHER = "S-0001", "S-0002"
ITEM_A, ITEM_B = "N900100A", "N900200B"
D_ORIG = dt.date(2025, 12, 10)


# --- builders ----------------------------------------------------------------------------------


def _num(v: str | None, flag: str = "ok") -> NumberValue:
    return NumberValue(text=v, value=Decimal(v) if v is not None else None, flag=flag)  # type: ignore[arg-type]


def _date(d: dt.date | None, flag: str = "ok") -> DateValue:
    return DateValue(text=d.isoformat() if d else None, value=d, flag=flag)  # type: ignore[arg-type]


def _line(
    item: str | None = ITEM_A,
    qty: str | None = "60",
    price: str | None = "2.50",
    when: dt.date | None = D_ORIG,
    kind: str = "delivery",
    **extra: Any,
) -> ReadLine:
    values: dict[str, Any] = {
        "order_ref": None,
        "innova_item": item,
        "supplier_item": "VT-0042",
        "item_fix": None,
        "quantity": _num(qty),
        "unit_text": "PZ",
        "unit": "NR",
        "unit_price": _num(price),
        "discount": _num(None, "missing"),
        "line_amount": _num(None, "missing"),
        "date": _date(when),
        "date_label": None,
        "date_kind": kind,
        "date_kind_source": "label",
        "requested_date": _date(None, "missing"),
        "evidence": None,
        "coerced": {},
    }
    return ReadLine(**(values | extra))


def _ref(number: str | None = "8036", series: str = "", year: int | None = 2025, **kw: Any):
    return OrderRef(
        text=number or "x",
        label="Vs. ordine",
        number=number,
        series=series,
        order_date=kw.get("order_date"),
        year=year,
        flag="ok",
    )


def _doc(lines: list[ReadLine], **extra: Any) -> ConfirmationDocument:
    values: dict[str, Any] = {
        "doc_type": "order_confirmation",
        "supplier_doc_number": "OC-1",
        "doc_date": _date(dt.date(2025, 11, 20)),
        "revision_text": None,
        "order_refs": [],
        "order_ref": _ref(),
        "order_ref_source": "label",
        "currency_text": "EUR",
        "number_style": "it",
        "lines": lines,
        "coerced": {},
        "usable": True,
        "unusable_reason": None,
        "lines_check": "ok",
        "values_checked": True,
    }
    return ConfirmationDocument(**(values | extra))


def _reading(*docs: ConfirmationDocument) -> ConfirmationReading:
    return ConfirmationReading(status="ok", model="fake", n_pdfs=1, documents=list(docs))


def _po(
    n: str = "8036",
    r: str = "1",
    item: str = ITEM_A,
    qty: float = 60,
    a: str = "2025",
    s: str = "",
    supplier: str = SUP,
) -> PoLine:
    return PoLine(a, s, n, r, supplier, item, qty, dt.date(2025, 11, 1), D_ORIG, None)


def _source(*lines: PoLine, price: float = 2.50) -> ContractPoSource:
    index = PackageIndex(lines, {})
    return ContractPoSource(index, {(p.a, p.s, p.n, p.r): price for p in lines})


def _check(doc: ConfirmationDocument, source: ContractPoSource, **kw: Any) -> DocumentCheck:
    (result,) = check_reading(_reading(doc), source, ship_days=SHIP, **kw)
    return result


def _kinds(check: DocumentCheck) -> list[str]:
    assert check.result is not None
    return [m.kind for m in check.result.mismatches]


# --- the table ----------------------------------------------------------------------------------

PO = (_po(),)

CASES: list[tuple[str, ConfirmationDocument, tuple[PoLine, ...], str, str | None, list[str]]] = [
    # name, document, PO lines, status, verdict (or reason), mismatch kinds
    ("same as the PO", _doc([_line()]), PO, "checked", "matched", []),
    ("different quantity", _doc([_line(qty="50")]), PO, "checked", "mismatch", ["quantity"]),
    (
        "ship date + ship days = d_original",
        _doc([_line(when=D_ORIG - dt.timedelta(days=SHIP), kind="ship")]),
        PO,
        "checked",
        "matched",
        [],
    ),
    # shipped on the requested date: late only by the assumed ship days, so to check
    (
        "ship date on the requested date",
        _doc([_line(when=D_ORIG, kind="ship")]),
        PO,
        "checked",
        "to_check",
        [],
    ),
    (
        "ship date after the requested date",
        _doc([_line(when=D_ORIG + dt.timedelta(days=1), kind="ship")]),
        PO,
        "checked",
        "mismatch",
        ["date"],
    ),
    ("wrong item", _doc([_line(item=ITEM_B)]), PO, "checked", "mismatch", ["wrong_item"]),
    (
        "two ERP lines of one item (30 + 30) confirmed as one line of 60",
        _doc([_line(qty="60")]),
        (_po(r="1", qty=30), _po(r="2", qty=30)),
        "checked",
        "matched",  # compared with the sum of the two PO lines
        [],
    ),
    (
        "order not found",
        _doc([_line()], order_ref=_ref("9999")),
        PO,
        "checked",
        "mismatch",
        ["po_not_found"],
    ),
    (
        # same items in both years: the only order of the document's year (step "two years")
        "order in two years, same items",
        _doc([_line()], order_ref=_ref(year=None)),
        (_po(a="2025"), _po(a="2024")),
        "checked",
        "matched",
        [],
    ),
    (
        "different series",
        _doc([_line()], order_ref=_ref(series="C")),
        (_po(s="B"),),
        "checked",
        "mismatch",
        ["po_not_found"],
    ),
    (
        "document not usable",
        _doc([_line()], usable=False, unusable_reason="codes_missing"),
        PO,
        "to_check",
        "codes_missing",
        [],
    ),
    (
        "not a confirmation",
        _doc([_line()], doc_type="email", usable=False, unusable_reason="not_a_confirmation"),
        PO,
        "not_confirmation",
        "not_a_confirmation",
        [],
    ),
    (
        "order number not chosen",
        _doc([_line()], order_ref=None, order_ref_source="ambiguous"),
        PO,
        "to_check",
        "po_ref_unclear",
        [],
    ),
    (
        "TH already converted by the reader",
        _doc(
            [
                _line(
                    qty="60.000",
                    price="2500",
                    unit_converted="TH",
                    unit_price_per_piece=Decimal("2.5"),
                )
            ]
        ),
        PO,
        "checked",
        "matched",
        [],
    ),
]


@pytest.mark.parametrize(
    ("name", "doc", "po", "status", "verdict_or_reason", "kinds"),
    CASES,
    ids=[c[0] for c in CASES],
)
def test_check_reading(
    name: str,
    doc: ConfirmationDocument,
    po: tuple[PoLine, ...],
    status: str,
    verdict_or_reason: str | None,
    kinds: list[str] | None,
) -> None:
    check = _check(doc, _source(*po))
    assert check.status == status
    if status == "checked":
        assert check.reason is None and check.result is not None
        assert check.result.verdict == verdict_or_reason
        assert check.result.text_verified is True
        if kinds is not None:
            assert sorted(set(_kinds(check))) == sorted(kinds)
    else:
        assert (check.reason, check.result) == (verdict_or_reason, None)


def test_two_po_lines_of_one_item_confirmed_as_one() -> None:
    """30 + 30 on the PO, 60 confirmed: the check compares the 60 with the sum of both PO lines
    (one pair, with a note), not a quantity mismatch plus a missing line."""
    check = _check(_doc([_line(qty="60")]), _source(_po(r="1", qty=30), _po(r="2", qty=30)))
    assert check.result is not None
    assert check.po_key == ("2025", "", "8036")
    assert not {"quantity", "missing_line"} & set(_kinds(check))
    (qty,) = [c for c in check.result.checks if c.field == "Quantity"]
    assert (qty.po_line, qty.status) == ("PO lines 1+2", "ok")


def test_values_not_checked_against_the_pdf_are_never_compared() -> None:
    """The bridge tells the check the values are verified: a document that says they were not
    (a reading from another source) goes to a person instead."""
    check = _check(_doc([_line()], values_checked=False), _source(*PO))
    assert (check.status, check.reason, check.result) == ("to_check", "values_not_checked", None)


def test_found_order_and_po_number() -> None:
    check = _check(_doc([_line()], order_ref=_ref(series="c")), _source(_po(s="C")))
    assert check.po_key == ("2025", "C", "8036") and check.po_number == "8036/C 2025"


def test_years_from_the_order_date_then_the_document() -> None:
    po = (_po(a="2025"), _po(a="2024"))
    by_date = _ref(year=None, order_date=dt.date(2024, 3, 1))
    assert _check(_doc([_line()], order_ref=by_date), _source(*po)).po_key == ("2024", "", "8036")
    # no year written: the document's year and the year before; only one of them has the order
    only_2024 = _check(_doc([_line()], order_ref=_ref(year=None)), _source(_po(a="2024")))
    assert only_2024.po_key == ("2024", "", "8036")
    far = _check(_doc([_line()], order_ref=_ref(year=None)), _source(_po(a="2022")))
    assert far.result is not None and "po_not_found" in _kinds(far)


def test_sender_supplier_filters_orders() -> None:
    po = (_po(s="A", supplier=SUP), _po(s="B", supplier=OTHER))
    doc = _doc([_line()])
    assert _check(doc, _source(*po)).reason == "po_ambiguous"
    assert _check(doc, _source(*po), sender_accounts=frozenset({SUP})).po_key == (
        "2025",
        "A",
        "8036",
    )
    assert _check(doc, _source(_po(supplier=OTHER)), sender_accounts=frozenset({SUP})).reason == (
        "po_other_supplier"
    )


@pytest.mark.parametrize("reason", ["values_not_in_pdf", "no_text", "no_lines"])
def test_every_unusable_reason_is_to_check(reason: str) -> None:
    check = _check(_doc([_line()], usable=False, unusable_reason=reason), _source(*PO))
    assert (check.status, check.reason) == ("to_check", reason)


def test_the_app_compares_a_ship_date_as_written() -> None:
    assert APP_SHIP == 0  # the owner's instruction (30 Nov 2026): no extra shipping days


# CONFIRMATION_SHIP_DAYS = 0 (the app's default): a ship date is compared with the PO date as it is
@pytest.mark.parametrize(
    ("shift", "verdict", "kinds", "days_late"),
    [
        (-3, "matched", [], None),
        (0, "matched", [], None),
        (2, "mismatch", ["date"], 2),
    ],
    ids=["ship before the requested date", "ship on it", "ship 2 days after"],
)
def test_ship_date_at_the_app_ship_days(
    shift: int, verdict: str, kinds: list[str], days_late: int | None
) -> None:
    doc = _doc([_line(when=D_ORIG + dt.timedelta(days=shift), kind="ship")])
    (check,) = check_reading(_reading(doc), _source(*PO), ship_days=APP_SHIP)
    assert check.status == "checked" and check.result is not None
    assert (check.result.verdict, _kinds(check)) == (verdict, kinds)
    assert [m.days_late for m in check.result.mismatches] == ([days_late] if days_late else [])


def test_values_not_ok_are_not_checked() -> None:
    line = _line(qty=None, quantity=_num("60", "from_number"), date=_date(D_ORIG, "ambiguous"))
    converted = to_check_line(line, EngineConfig())
    assert (converted.quantity, converted.delivery_date, converted.unit_price) == (None, None, 2.5)


def test_delivery_date_uses_the_engine_rule() -> None:
    sent = dt.date(2025, 12, 5)  # a Friday
    off = to_check_line(_line(when=sent, kind="ship"), EngineConfig(ship_days=SHIP))
    on = to_check_line(_line(when=sent, kind="ship"), EngineConfig(ship_days=SHIP, workdays="on"))
    unknown = to_check_line(_line(when=sent, kind="unknown"), EngineConfig(ship_days=SHIP))
    assert off.delivery_date == sent + dt.timedelta(days=SHIP)
    assert on.delivery_date is not None and on.delivery_date > off.delivery_date  # weekend skipped
    assert unknown.delivery_date == sent


@pytest.mark.parametrize(
    ("kind", "requested", "ship", "quoted"),
    [
        pytest.param("ship", _date(D_ORIG), D_ORIG, D_ORIG, id="ship_date_and_quoted_request"),
        pytest.param("delivery", _date(D_ORIG), None, D_ORIG, id="delivery_date_no_ship_date"),
        pytest.param("ship", _date(D_ORIG, "not_in_pdf"), D_ORIG, None, id="request_not_ok"),
    ],
)
def test_ship_and_requested_dates_reach_the_check(
    kind: str, requested: DateValue, ship: dt.date | None, quoted: dt.date | None
) -> None:
    out = to_check_line(_line(kind=kind, requested_date=requested), EngineConfig(ship_days=SHIP))
    assert (out.ship_date, out.requested_date) == (ship, quoted)


def test_line_fields_map() -> None:
    line = _line(discount=_num("10"), line_amount=_num("135.00"), supplier_item="VT-9")
    out = to_check_line(line, EngineConfig())
    assert (out.customer_item_code, out.supplier_item_code) == (ITEM_A, "VT-9")
    assert (out.quantity, out.unit_price, out.discount_pct, out.line_amount) == (60, 2.5, 10, 135)


# --- the contract source ----------------------------------------------------------------


def test_contract_source_from_the_package(tmp_path: Path) -> None:
    contract = tmp_path / cs.CONTRACT_DIR
    contract.mkdir()
    with duckdb.connect() as con:
        con.execute(
            "CREATE TABLE p AS SELECT * FROM (VALUES "
            "('2025','','8036','2','S-0001','N900200B',5.0,4.0,"
            "DATE '2025-11-01',DATE '2025-12-12',NULL::DATE,NULL::DATE),"
            "('2025','','8036','1','S-0001','N900100A',60.0,2.5,"
            "DATE '2025-11-01',DATE '2025-12-10',NULL::DATE,NULL::DATE)"
            ") t(a,s,n,r,supplier,item,qty,price,d_order,d_original,d_received,d_due)"
        )
        con.execute(f"COPY p TO '{contract / cs.PO_LINES.file}' (FORMAT parquet)")
        con.execute("CREATE TABLE i AS SELECT 'N900100A' ar_codart, 'S-0001' ar_forn, '' ar_forn2")
        con.execute(f"COPY i TO '{contract / cs.ITEM_MASTER.file}' (FORMAT parquet)")
    source = ContractPoSource.load(tmp_path)
    assert source.orders(8036, {2025}) == [("2025", "", "8036", SUP)]
    assert source.orders(8036, {2024}) == [] and source.orders(8036, None) != []
    first, second = source.po_lines_of("2025", "", "8036")
    assert (first.line_no, first.item, first.qty_ordered, first.unit_price) == (1, ITEM_A, 60, 2.5)
    assert first.d_original == D_ORIG and first.discount_pct is None
    assert first.supplier_item_code == "" and first.line_value is None
    assert second.unit_price == 4.0


# --- the ERP Parquet source (manual test only) ------------------------------------------


def _erp(folder: Path, rows: list[tuple[Any, ...]]) -> None:
    """Synthetic ERP tables, every value as TEXT (as the export may hold them)."""
    cols = [
        "mo_tipork",
        "mo_anno",
        "mo_serie",
        "mo_numord",
        "mo_riga",
        "mo_codart",
        "mo_quant",
        "mo_prezzo",
        "mo_scont1",
        "mo_scont2",
        "mo_scont3",
        "mo_scont4",
        "mo_scont5",
        "mo_scont6",
        "mo_datconsor",
        "mo_codarfo",
        "mo_valoremm",
    ]
    with duckdb.connect() as con:
        values = ", ".join(
            "(" + ", ".join("NULL" if v is None else f"'{v}'" for v in row) + ")" for row in rows
        )
        con.execute(f"CREATE TABLE m AS SELECT * FROM (VALUES {values}) t({', '.join(cols)})")
        con.execute(f"COPY m TO '{folder / 'movord_clean.parquet'}' (FORMAT parquet)")
        con.execute(
            "CREATE TABLE t AS SELECT * FROM (VALUES "
            "('O','2025',' b ','8036','S-0001'),('O','2025','A','8036','S-0002'),"
            "('C','2025','','8036','1234567')) x(td_tipork,td_anno,td_serie,td_numord,td_conto)"
        )
        con.execute(f"COPY t TO '{folder / 'testord_clean.parquet'}' (FORMAT parquet)")


ERP_ROWS = [
    # an order line with two discounts (10% then 5%): value = 100 × 2.00 × 0.9 × 0.95 = 171.00
    (
        "O",
        "2025",
        " b ",
        "8036",
        "1",
        "n900100a",
        "100",
        "2.00",
        "10",
        "5",
        "0",
        "0",
        "0",
        "0",
        "2025-12-10",
        "vt-0042",
        "171.00",
    ),
    (
        "O",
        "2025",
        " b ",
        "8036",
        "2",
        "N900200B",
        "5",
        "4",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "2025-12-12",
        "",
        "20",
    ),
    (
        "O",
        "2025",
        "A",
        "8036",
        "1",
        "N900300C",
        "1",
        "1",
        None,
        None,
        None,
        None,
        None,
        None,
        "2025-12-01",
        None,
        "1",
    ),
    # a customer order line with the same number: never read
    (
        "C",
        "2025",
        "",
        "8036",
        "1",
        "N900100A",
        "9",
        "9",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "2025-12-01",
        "",
        "81",
    ),
]


def test_erp_source_mapping(tmp_path: Path) -> None:
    _erp(tmp_path, ERP_ROWS)
    source = ErpParquetPoSource.load(tmp_path)
    assert sorted(source.orders(8036, {2025})) == [
        ("2025", "A", "8036", OTHER),
        ("2025", "B", "8036", SUP),
    ]
    first, second = source.po_lines_of("2025", "B", "8036")
    assert (first.line_no, first.item, first.qty_ordered, first.unit_price) == (1, ITEM_A, 100, 2.0)
    assert first.discount_pct == pytest.approx(14.5)  # 10 then 5, as one percentage
    assert (first.d_original, first.supplier_item_code) == (D_ORIG, "VT-0042")
    assert first.line_value is None  # never filled from the ERP value
    assert second.discount_pct == 0 and second.supplier_item_code == ""
    (third,) = source.po_lines_of("2025", "A", "8036")
    assert third.discount_pct is None  # no discount column has a value


def test_erp_source_feeds_the_bridge(tmp_path: Path) -> None:
    _erp(tmp_path, ERP_ROWS)
    source = ErpParquetPoSource.load(tmp_path)
    doc = _doc(
        [
            _line(qty="100", price="1.71", when=dt.date(2025, 12, 10)),
            _line(item=ITEM_B, qty="5", price="4", when=dt.date(2025, 12, 12)),
        ],
        order_ref=_ref(series="B"),
    )
    (check,) = check_reading(_reading(doc), source, ship_days=SHIP)
    assert check.po_key == ("2025", "B", "8036")
    # nothing differs, but the first PO line has a discount and no line value: its net price
    # is not known, so the price is not compared and the verdict is not "matched"
    assert check.result is not None and check.result.verdict == "to_check"
    assert check.result.mismatches == () and check.result.n_unknown == 1


def test_discount_scale_counts(tmp_path: Path) -> None:
    rows = [
        *ERP_ROWS[:3],
        # the same discount written as a fraction (0.10): the value fits the fraction reading
        (
            "O",
            "2025",
            " b ",
            "8036",
            "3",
            "N900400D",
            "10",
            "10",
            "0.10",
            "0",
            "0",
            "0",
            "0",
            "0",
            "2025-12-10",
            "",
            "90",
        ),
        # neither reading gives the value
        (
            "O",
            "2025",
            " b ",
            "8036",
            "4",
            "N900500E",
            "10",
            "10",
            "10",
            "0",
            "0",
            "0",
            "0",
            "0",
            "2025-12-10",
            "",
            "50",
        ),
    ]
    _erp(tmp_path, rows)
    counts = discount_scale_counts(ErpParquetPoSource.load(tmp_path).lines)
    assert counts == {"percent": 1, "fraction": 1, "both": 0, "neither": 1, "no_discount": 2}


@pytest.mark.parametrize(
    ("discounts", "pct"),
    [((10, 5), 14.5), ((0, 0), 0), ((None, None), None), ((50,), 50), ((None, 20), 20)],
)
def test_combined_discount(discounts: tuple[float | None, ...], pct: float | None) -> None:
    got = combined_discount_pct(discounts)
    assert got == (pytest.approx(pct) if pct is not None else None)


# --- after the first real run: series without a letter, one line against one line ------------


@pytest.mark.parametrize(
    ("series_written", "po_series", "key_series", "notes"),
    [
        ("", ("", "C"), "", ()),  # no series written: the blank series first
        ("", ("C",), "C", ("series_assumed",)),  # no blank-series order: the only other one
        ("C", ("", "C"), "C", ()),  # series written: as before
    ],
)
def test_series_when_none_is_written(
    series_written: str, po_series: tuple[str, ...], key_series: str, notes: tuple[str, ...]
) -> None:
    doc = _doc([_line()], order_ref=_ref("406", series=series_written))
    check = _check(doc, _source(*(_po(n="406", s=s) for s in po_series)))
    assert check.status == "checked" and check.po_key == ("2025", key_series, "406")
    assert check.notes == notes
    assert check.result is not None
    assert any("series" in n for n in check.result.notes) is bool(notes)


def test_no_blank_series_and_two_others_is_ambiguous() -> None:
    doc = _doc([_line()], order_ref=_ref("406"))
    check = _check(doc, _source(_po(n="406", s="C"), _po(n="406", s="D")))
    assert (check.status, check.reason) == ("to_check", "po_ambiguous")


def test_one_line_against_one_descriptive_po_line_is_paired() -> None:
    # PO: one descriptive line (item "D", 2 pieces); confirmation: one line, supplier code only
    doc = _doc([_line(item=None, qty="1", supplier_item="VT-7788")])
    check = _check(doc, _source(_po(item="D", qty=2)))
    assert check.notes == ("paired_single_line",)
    assert check.result is not None and _kinds(check) == ["quantity"]
    assert any("paired" in n for n in check.result.notes)


def test_one_line_with_the_same_code_is_unchanged() -> None:
    check = _check(_doc([_line(qty="50")]), _source(_po(qty=60)))
    assert check.notes == () and _kinds(check) == ["quantity"]


def test_two_po_lines_no_fallback() -> None:
    doc = _doc([_line(item=None, supplier_item="VT-7788")])
    check = _check(doc, _source(_po(item="D", r="1"), _po(item="E", r="2")))
    assert check.notes == ()
    # two descriptive PO lines: neither is given the line, neither is a missing line
    assert _kinds(check) == ["extra_line"]
    assert check.result is not None
    assert [c.status for c in check.result.checks if c.field == "Item"] == ["unknown", "unknown"]


def test_two_different_innova_codes_are_never_paired() -> None:
    check = _check(_doc([_line(item=ITEM_B)]), _source(_po(item=ITEM_A)))
    assert check.notes == () and _kinds(check) == ["wrong_item"]


def test_lines_without_a_code_do_not_count() -> None:
    charge = _line(item=None, supplier_item=None, qty="1", price="15.00")
    doc = _doc([_line(item=None, qty="1", supplier_item="VT-7788"), charge])
    check = _check(doc, _source(_po(item="D", qty=2)))
    assert check.notes == ("paired_single_line",)
    assert "quantity" in _kinds(check)


# --- the same order number in two years: chosen by the confirmed items -------------------------

TWO_YEARS = _ref("583", year=None)  # no year written: the document's year and the year before


def _two_years(items_2024: tuple[str, ...], items_2025: tuple[str, ...]) -> ContractPoSource:
    lines = [_po(n="583", a="2024", r=str(i), item=it) for i, it in enumerate(items_2024, 1)]
    lines += [_po(n="583", a="2025", r=str(i), item=it) for i, it in enumerate(items_2025, 1)]
    return _source(*lines)


@pytest.mark.parametrize(
    ("items_2024", "items_2025", "doc_year", "key_year", "notes"),
    [
        # the confirmed items are only on the 2025 order
        (("N900300C",), (ITEM_A, ITEM_B), 2025, "2025", ("order_by_items",)),
        # more items on the 2024 order than on the 2025 one
        ((ITEM_A, ITEM_B), (ITEM_A,), 2025, "2024", ("order_by_items",)),
        # the same items in both: the order of the document's year
        ((ITEM_A, ITEM_B), (ITEM_A, ITEM_B), 2025, "2025", ("order_by_document_year",)),
    ],
)
def test_same_number_in_two_years(
    items_2024: tuple[str, ...],
    items_2025: tuple[str, ...],
    doc_year: int,
    key_year: str,
    notes: tuple[str, ...],
) -> None:
    doc = _doc(
        [_line(item=ITEM_A), _line(item=ITEM_B, qty="5")],
        order_ref=TWO_YEARS,
        doc_date=_date(dt.date(doc_year, 1, 15)),
    )
    source = _two_years(items_2024, items_2025)
    check = _check(doc, source)
    assert check.status == "checked" and check.po_key == (key_year, "", "583")
    assert check.notes == notes
    assert check.result is not None and any("more than once" in n for n in check.result.notes)


def test_a_document_of_the_next_year() -> None:
    # document of January 2026: its year and the year before; the items are on the 2025 order
    doc = _doc([_line()], order_ref=TWO_YEARS, doc_date=_date(dt.date(2026, 1, 15)))
    source = _source(_po(n="583", a="2026", item=ITEM_B), _po(n="583", a="2025", item=ITEM_A))
    check = _check(doc, source)
    assert check.po_key == ("2025", "", "583") and check.notes == ("order_by_items",)


def test_no_item_in_common_stays_ambiguous() -> None:
    doc = _doc([_line(item="N900900Z")], order_ref=TWO_YEARS)
    check = _check(doc, _two_years((ITEM_A,), (ITEM_B,)))
    assert (check.status, check.reason) == ("to_check", "po_ambiguous")


def test_a_tie_without_an_order_of_the_document_year_stays_ambiguous() -> None:
    # document of 2025, the same items on two 2025 orders of different series (no blank one)
    doc = _doc([_line()], order_ref=_ref("583", year=None))
    check = _check(doc, _source(_po(n="583", s="C"), _po(n="583", s="D")))
    assert (check.status, check.reason) == ("to_check", "po_ambiguous")


def test_items_match_by_innova_base_and_supplier_code() -> None:
    # 2024: the item with a 3-digit suffix (same base); 2025: another item
    doc = _doc([_line(item="N900100A")], order_ref=TWO_YEARS)
    by_base = _check(doc, _two_years(("N900100A123",), (ITEM_B,)))
    assert by_base.po_key == ("2024", "", "583") and by_base.notes == ("order_by_items",)
    # by the supplier's code on the PO line (ERP source)
    lines = [
        PoConfirmLine(1, "N900300C", 10, 2.5, None, D_ORIG, supplier_item_code="VT-0042"),
    ]
    other = [PoConfirmLine(1, "N900400D", 10, 2.5, None, D_ORIG)]
    source = _FixedSource({("2024", "", "583"): lines, ("2025", "", "583"): other})
    doc = _doc([_line(item=None, supplier_item="vt-0042")], order_ref=TWO_YEARS)
    check = _check(doc, source)  # type: ignore[arg-type]
    assert check.po_key == ("2024", "", "583") and check.notes == ("order_by_items",)


def test_one_candidate_is_unchanged() -> None:
    check = _check(_doc([_line(item="N900900Z")], order_ref=TWO_YEARS), _two_years((), (ITEM_A,)))
    assert check.po_key == ("2025", "", "583") and check.notes == ()


def test_a_written_series_is_unchanged() -> None:
    doc = _doc([_line()], order_ref=_ref("583", series="C", year=None))
    po = (_po(n="583", a="2025", s="C"), _po(n="583", a="2024", s=""))
    check = _check(doc, _source(*po))
    assert check.po_key == ("2025", "C", "583") and check.notes == ()


class _FixedSource:
    """A PO source from a dict, for the supplier-code case (the contract has no such code)."""

    def __init__(self, orders: dict[tuple[str, str, str], list[PoConfirmLine]]) -> None:
        self._orders = orders

    def orders(self, n: int, years: Any) -> list[tuple[str, str, str, str]]:
        return [
            (a, s, n_, SUP)
            for (a, s, n_) in self._orders
            if int(n_) == n and (years is None or int(a) in years)
        ]

    def po_lines_of(self, a: str, s: str, n: str) -> list[PoConfirmLine]:
        return self._orders[(a, s, n)]
