"""Synthetic order-confirmation readings on a synthetic contract package, checked into a
confirmations store (`innova-agent confirmations seed-synthetic`; the e2e run and demos).

Every value comes from the synthetic package's `po_lines` (invented codes), changed on purpose
per case: one order confirmed as ordered, one with a quantity, a price, a date and an item that
differ, one whose order number cannot be read, and one document that is not a confirmation.
The readings go through the real step (`confirmations_nightly.run_confirmations`), so the store
holds what the nightly would write. Refused on a package that is not marked synthetic.
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from innova_agent.machine import read_synthetic_flag
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationLine,
    ConfirmationReading,
    DateValue,
    NumberValue,
    OrderRef,
)
from steps.s01_email_in.package import read_manifest
from steps.s03_po_line.confirmations_nightly import run_confirmations
from steps.s03_po_line.confirmations_store import ConfirmationsStore
from steps.shared.contract import schema as cs

MODEL = "synthetic"
WRONG_ITEM = "N000999Z"  # invented: no synthetic item has this code
# case -> the order it needs: at least this many lines
CASES: dict[str, int] = {
    "matched": 1,
    "quantity": 1,
    "price": 1,
    "date": 1,
    "item": 2,
    "po_ref_unclear": 1,
    "not_confirmation": 1,
}
LATE_DAYS = 20


class NotSyntheticError(RuntimeError):
    """The package is not marked synthetic: no generated reading goes next to real data."""


@dataclass(frozen=True)
class PoRow:
    a: str
    s: str
    n: str
    r: str
    item: str
    qty: float
    price: float
    d_order: dt.date
    d_original: dt.date


def _num(value: float | None) -> NumberValue:
    if value is None:
        return NumberValue(text=None, value=None, flag="missing")
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return NumberValue(text=text, value=Decimal(text), flag="ok")


def _date(value: dt.date | None) -> DateValue:
    if value is None:
        return DateValue(text=None, value=None, flag="missing")
    return DateValue(text=value.isoformat(), value=value, flag="ok")


def _line(
    po: PoRow,
    *,
    item: str | None = None,
    qty: float | None = None,
    price: float | None = None,
    when: dt.date | None = None,
) -> ConfirmationLine:
    return ConfirmationLine(
        order_ref=None,
        innova_item=item or po.item,
        supplier_item=None,
        item_fix=None,
        quantity=_num(po.qty if qty is None else qty),
        unit_text="PZ",
        unit="NR",
        unit_price=_num(po.price if price is None else price),
        discount=_num(None),
        line_amount=_num(None),
        date=_date(when or po.d_original),
        date_label=None,
        date_kind="delivery",
        date_kind_source="label",
        requested_date=_date(None),
        evidence=None,
        coerced={},
    )


def _document(lines: Sequence[PoRow], case: str, sent: dt.date) -> ConfirmationDocument:
    first = lines[0]
    out = []
    for i, po in enumerate(lines):
        change: dict[str, Any] = {}
        if i == 0 and case == "quantity":
            change["qty"] = po.qty + 10
        elif i == 0 and case == "price":
            change["price"] = round(po.price * 1.1 + 0.01, 4)
        elif i == 0 and case == "date":
            change["when"] = po.d_original + dt.timedelta(days=LATE_DAYS)
        elif i == 0 and case == "item":
            change["item"] = WRONG_ITEM
        out.append(_line(po, **change))
    unclear = case == "po_ref_unclear"
    ref = OrderRef(
        text=first.n,
        label="order",
        number=first.n,
        series=first.s or None,
        order_date=None,
        year=int(first.a),
        flag="ok",
    )
    not_conf = case == "not_confirmation"
    return ConfirmationDocument(
        doc_type="innova_purchase_order" if not_conf else "order_confirmation",
        supplier_doc_number=f"SYN-{case}",
        doc_date=_date(sent),
        revision_text=None,
        order_refs=[ref],
        order_ref=None if unclear else ref,
        order_ref_source="ambiguous" if unclear else "label",
        currency_text="EUR",
        number_style="it",
        lines=out,
        coerced={},
        usable=not not_conf,
        unusable_reason="not_a_confirmation" if not_conf else None,
        lines_check="ok",
        values_checked=not not_conf,
    )


def _orders(package_dir: Path, until: dt.date) -> list[list[PoRow]]:
    """Orders whose every line has an item, a quantity, a price and both dates, ordered by
    `until - 3` at the latest; in key order (deterministic)."""
    path = package_dir / cs.CONTRACT_DIR / cs.PO_LINES.file
    with duckdb.connect() as con:
        rows = con.execute(
            """
            SELECT a, coalesce(s, ''), n, r, upper(trim(item)), qty, price, d_order, d_original
            FROM read_parquet(?)
            WHERE (a, coalesce(s, ''), n) IN (
              SELECT (a, coalesce(s, ''), n) FROM read_parquet(?)
              GROUP BY a, coalesce(s, ''), n
              HAVING bool_and(item IS NOT NULL AND qty > 0 AND price > 0
                              AND d_order IS NOT NULL AND d_original IS NOT NULL)
                 AND max(d_order) <= ?)
              AND regexp_full_match(trim(n), '[0-9]+') AND regexp_full_match(trim(a), '[0-9]{4}')
            ORDER BY a, 2, n, try_cast(r AS INTEGER), r
            """,
            [str(path), str(path), until - dt.timedelta(days=3)],
        ).fetchall()
    orders: dict[tuple[str, str, str], list[PoRow]] = {}
    for a, s, n, r, item, qty, price, d_order, d_original in rows:
        line = PoRow(a, s, n, r, item, float(qty), float(price), d_order, d_original)
        orders.setdefault((a, s, n), []).append(line)
    # one order per number and year: a number reused across series would make the case ambiguous
    by_number: dict[tuple[str, str], int] = {}
    for a, _, n in orders:
        by_number[(a, n)] = by_number.get((a, n), 0) + 1
    return [lines for (a, _, n), lines in orders.items() if by_number[(a, n)] == 1]


def synthetic_readings(
    package_dir: Path, until: dt.date
) -> list[tuple[str, dt.date, ConfirmationReading]]:
    """(email id, sent date, reading) per case, each on its own order of the package."""
    orders = _orders(package_dir, until)
    used: set[int] = set()
    out = []
    for case, min_lines in CASES.items():
        pick = next(
            (i for i, o in enumerate(orders) if i not in used and len(o) >= min_lines), None
        )
        if pick is None:
            continue
        used.add(pick)
        lines = orders[pick]
        sent = max(p.d_order for p in lines) + dt.timedelta(days=2)
        doc = _document(lines, case, sent)
        reading = ConfirmationReading(status="ok", model=MODEL, n_pdfs=1, documents=[doc])
        out.append((f"syn-conf-{case}", sent, reading))
    return out


def seed_confirmations(package_dir: Path, store_path: Path) -> dict[str, int]:
    """Store the synthetic readings and check them as of the package's export date."""
    if read_synthetic_flag(package_dir / cs.CONTRACT_DIR / cs.MANIFEST) is not True:
        raise NotSyntheticError("the package is not marked synthetic")
    as_of = dt.date.fromisoformat(str(read_manifest(package_dir)["export_date"]))
    stored = 0
    with ConfirmationsStore(store_path) as store:
        for email_id, sent, reading in synthetic_readings(package_dir, as_of):
            stored += int(
                store.insert_reading(email_id, sent, reading, source="synthetic", synthetic=True)
            )
    counts = run_confirmations(
        store_path, package_dir, as_of, run_id="synthetic-seed", synthetic=True
    )
    return {"readings_stored": stored, **counts}
