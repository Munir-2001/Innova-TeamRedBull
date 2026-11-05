"""Hindsight truth for scoring the replay. **Scoring only: it never feeds a run.**

It reads end-state fields of the package (shipments and receipts), which the daily run never
reads beyond `as_of`. The definitions are the reference backtest's (`reference.run`):
- a customer line is truly late when shipped more than 7 days after its due, with
  due = coalesce(d_original, d_requested) (the engine's `customer_due`); unshipped = not late
- a PO line is truly late when received more than 7 days after `d_original`; unreceived = not late
"""

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from steps.shared.contract.reader import open_contract
from steps.shared.data.base import PoLineKey, norm, norm_key

LATE_TOLERANCE_DAYS = 7
CustomerKey = tuple[str, str, str]  # (ca, cn, cr), upper(trim()), as the engine's impact links


def customer_key(ca: str | None, cn: str | None, cr: str | None) -> CustomerKey:
    return (norm(ca) or "", norm(cn) or "", norm(cr) or "")


def is_late(planned: date | None, actual: date | None) -> bool:
    if planned is None or actual is None:
        return False
    return actual > planned + timedelta(days=LATE_TOLERANCE_DAYS)


@dataclass(frozen=True)
class Truth:
    customer_due: dict[CustomerKey, date]
    customer_late: frozenset[CustomerKey]
    po_late: frozenset[PoLineKey]

    def late_customers_due_within(self, start: date, end: date) -> frozenset[CustomerKey]:
        """The truly-late customer lines whose due falls within [start, end]."""
        return frozenset(k for k in self.customer_late if start <= self.customer_due[k] <= end)


def load_truth(data_dir: Path) -> Truth:
    _, con = open_contract(data_dir)
    try:
        customers = con.execute(
            "SELECT a, n, r, coalesce(d_original, d_requested), d_shipped FROM customer_lines"
        ).fetchall()
        lines = con.execute("SELECT a, s, n, r, d_original, d_received FROM po_lines").fetchall()
    finally:
        con.close()
    due: dict[CustomerKey, date] = {}
    late: set[CustomerKey] = set()
    for a, n, r, c_due, shipped in customers:
        key = customer_key(a, n, r)
        if c_due is None:
            continue
        due[key] = min(c_due, due.get(key, c_due))
        if is_late(c_due, shipped):
            late.add(key)
    po_late = {
        norm_key((str(a), str(s or ""), str(n), str(r)))
        for a, s, n, r, original, received in lines
        if is_late(original, received)
    }
    return Truth(due, frozenset(late), frozenset(po_late))
