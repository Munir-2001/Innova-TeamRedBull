# Step 3 · PO line: from a confirmation reading to the confirmation check: which documents
#   can be compared, which PO each one is about, and its lines in the check's shape.
# Input -> output: a `ConfirmationReading` (steps/confirmations) + a PO source -> one
#   `DocumentCheck` per document (checked / to_check / not_confirmation, with the check's result).
# Called by: scripts/try_confirmation_reader.py --check (manual test); the Confirmations list
#   later (#53).
"""From the reader's output to `confirmation_check.check_confirmation`, in plain code.

Nothing is re-implemented here: the order is found through a PO source (the app's is built on
`link.PackageIndex`), the ship-to-arrival rule is `s04_new_date.arrival.arrival_date`, and the
comparison is `check_confirmation`, unchanged.

Per document of the reading:
1. not usable (`usable == False`): never compared. `not_a_confirmation` -> `not_confirmation`;
   any other reason (`codes_missing`, `values_not_in_pdf`, `no_text`, `no_lines`) -> `to_check`
   with that reason. A usable document whose values were not checked against the PDF text
   (`values_checked == False`, e.g. a reading from another source) -> `to_check`,
   `values_not_checked`: step 5 tells the check they were.
2. Innova's order number not chosen by the reader (`order_ref_source` ambiguous / none, or no
   readable number) -> `to_check`, `po_ref_unclear`.
3. the order: number and series from `order_ref` (series compared with upper(trim()); a
   reference written without a series matches every series of the number). Years: the year
   written with the reference, else the year of its date (only that year); else the document
   date's year and the year before (both); else every year. With the email's supplier
   accounts known, only that supplier's orders count. A reference without a series means
   the blank series: only when no order of that number has it, another series is used (note
   `series_assumed`). Several candidates left (order numbers restart every year, so the same
   number is often in two years): the one with the most confirmed items wins
   (`order_by_items`); a tie goes to the only tied order of the document's year
   (`order_by_document_year`). No order -> the check runs with
   `po_lines=None` ("PO not found"); orders found but none of the sender's supplier ->
   `to_check`, `po_other_supplier`; still more than one order -> `to_check`, `po_ambiguous`.
4. each line becomes the check's `ConfirmationLine`: Innova item, supplier item, quantity (TH
   already × 1000 by the reader), unit price (per piece when the reader converted a thousands
   unit), discount %, line amount, and the delivery date = the line's date through
   `arrival_date` (ship date + ship days, the app's CONFIRMATION_SHIP_DAYS, default 0 = the
   ship date as written; a delivery or unknown date as it is), with the ship
   date as written (`ship_date`) and Innova's requested date as the document quotes it
   (`requested_date`, flag `ok` only), so the check can tell a slip from an assumption. A
   value whose flag is not `ok` is None: "not checked" for the check, so its verdict is
   `to_check`, never `matched`; a value the reader did not find in the PDF text (`not_in_pdf`)
   is also named in the line's `unverified`. A discount that was read but cannot be used, with
   no usable line amount to tell gross from net, leaves the price unknown. Fallback pairing:
   exactly one
   confirmed line with a code and exactly one PO line, with codes that differ (e.g. a
   descriptive PO item "D"), are paired by giving the confirmed line the PO item (note
   `paired_single_line`); lines without any code (charges) do not count; two different
   Innova codes are never paired (a wrong item).
5. `check_confirmation(..., text_verified=True)`: the reader has already checked that every value
   it kept is written in the PDF's text (a document where one is not is not usable, step 1).

Two PO sources (`PoSource`): `ContractPoSource` (the app: the contract package's `po_lines`,
through `PackageIndex`, with the price) and `ErpParquetPoSource` (manual test only: the ERP
Parquet export, with the supplier's code and the discounts).
"""

import datetime as dt
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Protocol

import duckdb

from steps.confirmations.normalize import innova_base, is_innova_item
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationReading,
    DateValue,
    NumberValue,
)
from steps.confirmations.read import ConfirmationLine as ReadLine
from steps.s03_po_line.confirmation_check import (
    ConfirmationConfig,
    ConfirmationLine,
    ConfirmationResult,
    PoConfirmLine,
    base_code,
    check_confirmation,
    parse_date,
    to_float,
)
from steps.s03_po_line.link import PackageIndex
from steps.s04_new_date.arrival import arrival_date
from steps.shared.contract import schema as cs
from steps.shared.engine.schema import EngineConfig, Workdays

DocStatus = Literal["checked", "to_check", "not_confirmation"]
OrderKey = tuple[str, str, str]  # (a, s, n), as the source holds them
OrderRow = tuple[str, str, str, str]  # (a, s, n, supplier)


class PoSource(Protocol):
    """Where the bridge finds an order and its lines."""

    def orders(self, n: int, years: Collection[int] | None) -> list[OrderRow]:
        """Every order with number `n` in `years` (None = any year), all series."""
        ...

    def po_lines_of(self, a: str, s: str, n: str) -> list[PoConfirmLine]:
        """The order's lines in the check's shape."""
        ...


@dataclass(frozen=True)
class DocumentCheck:
    """One document of the reading: compared or why not."""

    index: int  # position of the document in the reading
    status: DocStatus
    reason: str | None  # why it was not compared (None when checked)
    po_key: OrderKey | None
    po_number: str  # as passed to the check ("8036/C 2025"); "" when no number was chosen
    result: ConfirmationResult | None  # the check's result when compared
    # what the bridge assumed: "series_assumed", "paired_single_line" (also in result.notes)
    notes: tuple[str, ...] = ()


NOTE_TEXT = {
    "series_assumed": "The confirmation writes the order number without a series and no order "
    "has the blank series: the only order of another series was used.",
    "paired_single_line": "One confirmed line and one PO line with different codes: they were "
    "paired, so quantity, price and date are compared.",
    "order_by_items": "The order number exists more than once (another year or series): the "
    "order with the most items of the confirmation was used.",
    "order_by_document_year": "The order number exists more than once with the same items: the "
    "only order of the document's year was used.",
}


# --- the bridge -------------------------------------------------------------------------------


def check_reading(
    reading: ConfirmationReading,
    po_source: PoSource,
    *,
    ship_days: int,
    sender_accounts: frozenset[str] = frozenset(),
    cfg: ConfirmationConfig | None = None,
    workdays: Workdays = "off",
) -> list[DocumentCheck]:
    """One `DocumentCheck` per document of `reading` (see the module docstring). `ship_days` and
    `workdays` are the engine's settings (`EngineConfig`): the same arrival rule as the delays.
    `sender_accounts`: the email sender's supplier accounts (empty when unknown)."""
    engine = EngineConfig(ship_days=ship_days, workdays=workdays, arrival="announced")
    accounts = frozenset(_code(a) for a in sender_accounts if _code(a))
    return [
        _check_document(i, doc, po_source, engine, accounts, cfg)
        for i, doc in enumerate(reading.documents)
    ]


def _check_document(
    index: int,
    doc: ConfirmationDocument,
    source: PoSource,
    engine: EngineConfig,
    accounts: frozenset[str],
    cfg: ConfirmationConfig | None,
) -> DocumentCheck:
    def not_compared(status: DocStatus, reason: str, key: OrderKey | None = None) -> DocumentCheck:
        return DocumentCheck(index, status, reason, key, number, None)

    number = ""
    if not doc.usable:
        if doc.unusable_reason == "not_a_confirmation":
            return not_compared("not_confirmation", "not_a_confirmation")
        return not_compared("to_check", doc.unusable_reason or "not_usable")
    if not doc.values_checked:
        return not_compared("to_check", "values_not_checked")
    ref = doc.order_ref
    if doc.order_ref_source in ("ambiguous", "none") or ref is None or not ref.number:
        return not_compared("to_check", "po_ref_unclear")
    if not ref.number.isdigit():
        return not_compared("to_check", "po_ref_unclear")
    series = _code(ref.series)
    years = _years(ref.year, ref.order_date, doc.doc_date)
    number = _po_number(ref.number, series, years)
    found = [
        o for o in source.orders(int(ref.number), years) if not series or _code(o[1]) == series
    ]
    mine = [o for o in found if not accounts or _code(o[3]) in accounts]
    if found and not mine:
        return not_compared("to_check", "po_other_supplier")
    notes: list[str] = []
    if not series and mine:
        blank = [o for o in mine if _code(o[1]) == ""]
        if blank:
            mine = blank
    keys = list(dict.fromkeys((a, s, n) for a, s, n, _ in mine))
    lines = [to_check_line(line, engine) for line in doc.lines]
    if len(keys) > 1:
        when = doc.doc_date.value if doc.doc_date.flag == "ok" else None
        picked, how = pick_order_by_items(keys, lines, source, when.year if when else None)
        if picked is None:
            return not_compared("to_check", "po_ambiguous")
        keys = [picked]
        notes.append(how)
    if not series and keys and _code(keys[0][1]) != "":
        notes.insert(0, "series_assumed")
    key = keys[0] if keys else None
    po_lines = source.po_lines_of(*key) if key else None
    if po_lines is not None:
        lines, paired = pair_single_line(lines, po_lines)
        if paired:
            notes.append("paired_single_line")
    result = check_confirmation(
        lines,
        po_lines,
        verify_notes=[NOTE_TEXT[n] for n in notes],
        po_number=number,
        cfg=cfg,
        text_verified=True,
    )
    return DocumentCheck(index, "checked", None, key, number, result, tuple(notes))


def _same_item(cl: ConfirmationLine, po: PoConfirmLine) -> bool:
    """The confirmed line names the PO line's item: the Innova code (or its base N + 6 digits +
    letter), or the supplier's code equal to the PO line's."""
    if cl.customer_item_code:
        if base_code(cl.customer_item_code) == base_code(po.item):
            return True
        conf_base, po_base = innova_base(cl.customer_item_code), innova_base(po.item)
        if conf_base is not None and conf_base == po_base:
            return True
    return bool(cl.supplier_item_code and po.supplier_item_code) and base_code(
        cl.supplier_item_code
    ) == base_code(po.supplier_item_code)


def pick_order_by_items(
    keys: Sequence[OrderKey],
    lines: Sequence[ConfirmationLine],
    source: PoSource,
    doc_year: int | None,
) -> tuple[OrderKey | None, str]:
    """Several candidate orders (the same number in two years, or two series): the one with the
    most confirmed lines naming one of its items (`order_by_items`), when that count is at least
    1 and no other order has it. A tie at that count: the only tied order of the document's year
    (`order_by_document_year`). Otherwise None: the caller reports `po_ambiguous`."""
    counts: dict[OrderKey, int] = {}
    for key in keys:
        po_lines = source.po_lines_of(*key)
        counts[key] = sum(1 for cl in lines if any(_same_item(cl, po) for po in po_lines))
    best = max(counts.values(), default=0)
    if best < 1:
        return None, ""
    tied = [k for k, c in counts.items() if c == best]
    if len(tied) == 1:
        return tied[0], "order_by_items"
    of_year = [k for k in tied if doc_year is not None and k[0].strip() == str(doc_year)]
    if len(of_year) == 1:
        return of_year[0], "order_by_document_year"
    return None, ""


def pair_single_line(
    lines: Sequence[ConfirmationLine], po_lines: Sequence[PoConfirmLine]
) -> tuple[list[ConfirmationLine], bool]:
    """Exactly one confirmed line with a code against exactly one PO line, codes different:
    the confirmed line takes the PO item, so the check compares the two. Lines without any
    code are left out of the count and unchanged. Not when both codes are Innova codes (they
    differ: a wrong item, which the check must report)."""
    coded = [i for i, cl in enumerate(lines) if cl.customer_item_code or cl.supplier_item_code]
    if len(coded) != 1 or len(po_lines) != 1:
        return list(lines), False
    cl, po = lines[coded[0]], po_lines[0]
    same_item = bool(cl.customer_item_code) and base_code(cl.customer_item_code) == base_code(
        po.item
    )
    same_supplier_code = bool(cl.supplier_item_code and po.supplier_item_code) and base_code(
        cl.supplier_item_code
    ) == base_code(po.supplier_item_code)
    # two different Innova codes are a real wrong item: never hidden by pairing
    both_innova = is_innova_item(cl.customer_item_code) and is_innova_item(po.item)
    if same_item or same_supplier_code or both_innova:
        return list(lines), False
    out = list(lines)
    out[coded[0]] = replace(cl, customer_item_code=po.item)
    return out, True


def _years(
    year: int | None, order_date: dt.date | None, doc_date: DateValue
) -> frozenset[int] | None:
    """The years an order may belong to: written -> that one; else the document's year and the
    year before; else None (any)."""
    if year is not None:
        return frozenset({year})
    if order_date is not None:
        return frozenset({order_date.year})
    if doc_date.flag == "ok" and doc_date.value is not None:
        return frozenset({doc_date.value.year, doc_date.value.year - 1})
    return None


def _po_number(number: str, series: str, years: frozenset[int] | None) -> str:
    text = f"{number}/{series}" if series else number
    return f"{text} {'/'.join(str(y) for y in sorted(years))}" if years else text


def _ok_number(value: NumberValue) -> float | None:
    return float(value.value) if value.flag == "ok" and value.value is not None else None


_UNVERIFIED = {"quantity": "quantity", "unit_price": "unit_price", "date": "delivery_date"}


def to_check_line(line: ReadLine, engine: EngineConfig) -> ConfirmationLine:
    """A reader line in the check's shape. Values whose flag is not `ok` are None (not
    checked); the ones not written in the PDF text are named in `unverified`. The delivery
    date goes through the engine's arrival rule (`arrival_date`)."""
    price = _ok_number(line.unit_price)
    if price is not None and line.unit_price_per_piece is not None:
        price = float(line.unit_price_per_piece)
    amount = _ok_number(line.line_amount)
    if line.discount.flag not in ("ok", "missing") and amount is None:
        # a discount was read but cannot be used, and no amount tells gross from net
        price = None
    unverified = tuple(
        name for field, name in _UNVERIFIED.items() if getattr(line, field).flag == "not_in_pdf"
    )
    delivery = ship = None
    if line.date.flag == "ok" and line.date.value is not None:
        delivery = arrival_date(line.date.value, {"date_kind": line.date_kind}, engine, None)
        ship = line.date.value if line.date_kind == "ship" else None
    requested = line.requested_date
    return ConfirmationLine(
        customer_item_code=line.innova_item or "",
        supplier_item_code=line.supplier_item or "",
        quantity=_ok_number(line.quantity),
        unit_price=price,
        discount_pct=_ok_number(line.discount),
        delivery_date=delivery,
        line_amount=amount,
        unverified=unverified,
        ship_date=ship,
        requested_date=requested.value if requested.flag == "ok" else None,
    )


def _code(value: object) -> str:
    return str(value or "").strip().upper()


# --- PO source 1: the contract package (the app) --------------------------------------------


class ContractPoSource:
    """The contract package's `po_lines`: orders and lines from `PackageIndex.by_order` (every
    series of a number), the price from `po_lines.price` by line key. The contract has no
    supplier item code and no discount: both stay empty. `line_value` is never filled (see
    `PoConfirmLine`)."""

    def __init__(self, index: PackageIndex, prices: Mapping[tuple[str, str, str, str], float]):
        self.index = index
        self.prices = prices
        # order number -> its (year, number) keys, so a lookup does not scan every order
        self.by_number: dict[int, list[tuple[str, int]]] = {}
        for key in index.by_order:
            self.by_number.setdefault(key[1], []).append(key)

    @classmethod
    def load(cls, data_dir: Path) -> "ContractPoSource":
        """Read-only, from `DATA_DIR/contract`."""
        path = data_dir / cs.CONTRACT_DIR / cs.PO_LINES.file
        with duckdb.connect() as con:
            rows = con.execute(
                "SELECT a, s, n, r, price FROM read_parquet(?)", [str(path)]
            ).fetchall()
        prices = {(a, s, n, r): float(p) for a, s, n, r, p in rows if p is not None}
        return cls(PackageIndex.load(data_dir), prices)

    def orders(self, n: int, years: Collection[int] | None) -> list[OrderRow]:
        out: dict[OrderKey, str] = {}
        for a, number in self.by_number.get(n, []):
            if years is not None and not (a.isdigit() and int(a) in years):
                continue
            for line in self.index.by_order[(a, number)]:
                out.setdefault((line.a, line.s, line.n), line.supplier)
        return [(a, s, n_, sup) for (a, s, n_), sup in out.items()]

    def po_lines_of(self, a: str, s: str, n: str) -> list[PoConfirmLine]:
        lines = [
            p
            for p in self.index.by_order.get((a.strip(), int(n)), [])
            if (p.a, p.s, p.n) == (a, s, n)
        ]
        return [
            PoConfirmLine(
                line_no=_line_no(p.r),
                item=p.item,
                qty_ordered=p.qty,
                unit_price=self.prices.get((p.a, p.s, p.n, p.r)),
                discount_pct=None,
                d_original=p.d_original,
            )
            for p in sorted(lines, key=lambda p: _line_no(p.r))
        ]


def _line_no(r: str) -> int:
    return int(r) if str(r).strip().isdigit() else 0


# --- PO source 2: the ERP Parquet export (manual test only) ----------------------------------

MOVORD = "movord_clean.parquet"
TESTORD = "testord_clean.parquet"
DISCOUNT_COLUMNS = tuple(f"mo_scont{i}" for i in range(1, 7))

# Lines and header of the ERP's order tables, every value read as text and converted in Python.
# Purchase orders only (`mo_tipork = 'O'`); the header gives the supplier (`td_conto`), joined
# on the order key (type, year, series, number).
_ERP_SQL = """
SELECT
    trim(CAST(m.mo_anno AS VARCHAR)), upper(trim(CAST(m.mo_serie AS VARCHAR))),
    trim(CAST(m.mo_numord AS VARCHAR)), trim(CAST(m.mo_riga AS VARCHAR)),
    upper(trim(CAST(m.mo_codart AS VARCHAR))), CAST(m.mo_quant AS VARCHAR),
    CAST(m.mo_prezzo AS VARCHAR),
    CAST(m.mo_scont1 AS VARCHAR), CAST(m.mo_scont2 AS VARCHAR), CAST(m.mo_scont3 AS VARCHAR),
    CAST(m.mo_scont4 AS VARCHAR), CAST(m.mo_scont5 AS VARCHAR), CAST(m.mo_scont6 AS VARCHAR),
    CAST(m.mo_datconsor AS VARCHAR), upper(trim(CAST(m.mo_codarfo AS VARCHAR))),
    CAST(m.mo_valoremm AS VARCHAR), upper(trim(CAST(t.td_conto AS VARCHAR)))
FROM read_parquet(?) m
LEFT JOIN read_parquet(?) t
  ON trim(CAST(t.td_tipork AS VARCHAR)) = trim(CAST(m.mo_tipork AS VARCHAR))
 AND trim(CAST(t.td_anno AS VARCHAR)) = trim(CAST(m.mo_anno AS VARCHAR))
 AND upper(trim(CAST(t.td_serie AS VARCHAR))) = upper(trim(CAST(m.mo_serie AS VARCHAR)))
 AND trim(CAST(t.td_numord AS VARCHAR)) = trim(CAST(m.mo_numord AS VARCHAR))
WHERE upper(trim(CAST(m.mo_tipork AS VARCHAR))) = 'O'
"""


@dataclass(frozen=True)
class ErpLine:
    a: str
    s: str
    n: str
    r: str
    supplier: str
    line: PoConfirmLine
    gross: float | None  # quantity × price, for the discount-scale check
    discounts: tuple[float, ...]  # the non-zero discounts as written
    valoremm: float | None  # the ERP's line value


def combined_discount_pct(discounts: Iterable[float | None]) -> float | None:
    """The cascade of discounts as ONE percentage: 10 then 5 -> 14.5. Percentages, as the check
    uses them. None when no discount column has a value; 0 when all are zero."""
    values = [d for d in discounts if d is not None]
    if not values:
        return None
    left = 1.0
    for d in values:
        left *= 1 - d / 100
    return round((1 - left) * 100, 10)


def discount_scale_counts(lines: Iterable[ErpLine]) -> dict[str, int]:
    """Which reading of `mo_scont1..6` rebuilds `mo_valoremm` from quantity × price, counted over
    the lines with a discount and a value: `percent` (10 = 10%), `fraction` (0.10 = 10%), `both`,
    `neither`. Counts only: it tells whether the percent reading used here is right."""
    counts = {"percent": 0, "fraction": 0, "both": 0, "neither": 0, "no_discount": 0}
    for line in lines:
        if not line.discounts or line.gross is None or not line.valoremm:
            counts["no_discount"] += 1
            continue
        tolerance = max(0.01, 0.0005 * abs(line.valoremm))
        pct, frac = line.gross, line.gross
        for d in line.discounts:
            pct *= 1 - d / 100
            frac *= 1 - d
        fits = (abs(pct - line.valoremm) <= tolerance, abs(frac - line.valoremm) <= tolerance)
        key = {(True, True): "both", (True, False): "percent", (False, True): "fraction"}
        counts[key.get(fits, "neither")] += 1
    return counts


class ErpParquetPoSource:
    """The ERP export's order tables, for the manual test (`try_confirmation_reader.py --check`).

    Mapping (`movord_clean.parquet` lines, `testord_clean.parquet` header), purchase orders only
    (`mo_tipork = 'O'`): a = `mo_anno`, s = upper(trim(`mo_serie`)), n = `mo_numord`, r =
    `mo_riga`, item = `mo_codart`, qty = `mo_quant`, price = `mo_prezzo`, discount = the cascade
    of `mo_scont1..6` read as percentages (`combined_discount_pct`), d_original = `mo_datconsor`,
    supplier_item_code = `mo_codarfo`, supplier = the header's `td_conto` (joined on type, year,
    series, number). Values are read as text and converted with the check's own `to_float` /
    `parse_date`. `line_value` is not filled: whether `mo_valoremm` is a stated total or just
    quantity × price is not known (see `PoConfirmLine`); `discount_scale_counts` uses it only to
    count which discount reading fits."""

    def __init__(self, lines: Iterable[ErpLine]):
        self.lines = list(lines)
        self.by_number: dict[int, list[ErpLine]] = {}
        for line in self.lines:
            if line.n.isdigit():
                self.by_number.setdefault(int(line.n), []).append(line)

    @classmethod
    def load(cls, folder: Path) -> "ErpParquetPoSource":
        with duckdb.connect() as con:
            rows = con.execute(_ERP_SQL, [str(folder / MOVORD), str(folder / TESTORD)]).fetchall()
        return cls(_erp_line(row) for row in rows)

    def orders(self, n: int, years: Collection[int] | None) -> list[OrderRow]:
        out: dict[OrderKey, str] = {}
        for line in self.by_number.get(n, []):
            if years is not None and not (line.a.isdigit() and int(line.a) in years):
                continue
            out.setdefault((line.a, line.s, line.n), line.supplier)
        return [(a, s, n_, sup) for (a, s, n_), sup in out.items()]

    def po_lines_of(self, a: str, s: str, n: str) -> list[PoConfirmLine]:
        lines = [x for x in self.by_number.get(int(n), []) if (x.a, x.s, x.n) == (a, s, n)]
        return [x.line for x in sorted(lines, key=lambda x: x.line.line_no)]


def _erp_line(row: Sequence[str | None]) -> ErpLine:
    a, s, n, r, item, qty_t, price_t = row[:7]
    discounts_t = row[7 : 7 + len(DISCOUNT_COLUMNS)]
    d_t, supplier_code, value_t, supplier = row[7 + len(DISCOUNT_COLUMNS) :]
    qty, price = to_float(qty_t), to_float(price_t)
    discounts = [to_float(d) for d in discounts_t]
    return ErpLine(
        a=a or "",
        s=s or "",
        n=n or "",
        r=r or "",
        supplier=supplier or "",
        line=PoConfirmLine(
            line_no=_line_no(r or ""),
            item=item or "",
            qty_ordered=qty,
            unit_price=price,
            discount_pct=combined_discount_pct(discounts),
            d_original=parse_date(d_t),
            supplier_item_code=supplier_code or "",
        ),
        gross=qty * price if qty is not None and price is not None else None,
        discounts=tuple(d for d in discounts if d),
        valoremm=to_float(value_t),
    )
