# Step 4 · New date: when the delayed line really arrives: ship days, the partial split, and in
#   risk mode the supplier's p80 re-slip known as of the email date.
# Input -> output: event + EngineConfig + re-slip history -> the delayed and the baseline arrivals.
# Called by: steps/pipeline/impact_event.py, shared/engine/run.py, the expected_arrival and
#   impact tools.
"""Arrival of the delayed PO line, ported as is from the event loop of `build_impact_v0.py::main`.

Dates are `datetime.date`, missing = None. Kept on purpose for parity: the p80 re-slip is
truncated to an integer toward zero, and ship days are calendar days.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from steps.shared.engine.schema import EngineConfig

Row = dict[str, Any]
Arrival = tuple[date, float]
History = tuple[str, date, date | None]  # (po_supplier, new_date, d_received)

RESLIP_QUANTILE = 0.8


# Step 8 · Supplier score:
@dataclass(frozen=True)
class Reslip:
    """Supplier re-slip known as of the email date (risk arrival mode)."""

    supplier_p80: float | None
    supplier_n: int
    all_p80: float | None


# Step 8 · Supplier score:
def quantile_cont(values: Sequence[float], q: float) -> float | None:
    """DuckDB `quantile_cont`: linear interpolation between sorted neighbours; None when empty."""
    if not values:
        return None
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return float(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo))


# Step 8 · Supplier score:
def reslip(history: Sequence[History], supplier: str | None, as_of: date) -> Reslip:
    """`history`: (po_supplier, new_date, d_received) of every delay event; rows received before
    `as_of` give the p80 of (received - announced) days, for the supplier and for all suppliers."""
    known = [h for h in history if h[2] is not None and h[2] < as_of]
    mine = [h for h in known if supplier is not None and h[0] == supplier]
    return Reslip(
        supplier_p80=quantile_cont(_reslip_days(mine), RESLIP_QUANTILE),
        supplier_n=len(mine),
        all_p80=quantile_cont(_reslip_days(known), RESLIP_QUANTILE),
    )


# Step 8 · Supplier score:
def _reslip_days(rows: Sequence[History]) -> list[float]:
    return [float((rec - new).days) for _, new, rec in rows if rec is not None and new is not None]


# Step 4 · New date:
def arrival_shift(event: Row, cfg: EngineConfig, slip: Reslip | None) -> timedelta:
    """Days added to every announced date: ship days (date_kind = ship) plus the p80 re-slip
    in risk mode."""
    shift = timedelta(days=cfg.ship_days) if event["date_kind"] == "ship" else timedelta(0)
    if cfg.arrival != "risk" or slip is None:
        return shift
    use_supplier = slip.supplier_p80 is not None and slip.supplier_n >= cfg.reslip_min_events
    p80 = slip.supplier_p80 if use_supplier else slip.all_p80
    # reference: int() truncates the p80 toward zero; negative re-slips add nothing
    return shift + (timedelta(days=max(int(p80), 0)) if p80 is not None else timedelta(0))


# Step 4 · New date:
def event_qty(event: Row) -> float:
    qty = event["qty_used"] if event["qty_used"] is not None else event["po_qty"]
    return float(qty) if qty is not None else 0.0


# Step 4 · New date:
def delayed_arrivals(
    event: Row, cfg: EngineConfig, slip: Reslip | None
) -> tuple[list[Arrival], list[Arrival]]:
    """(delayed, base): the delayed line's arrivals at the announced date(s) and at its original
    promise. A partial split gives two arrivals."""
    qty = event_qty(event)
    shift = arrival_shift(event, cfg, slip)
    base: list[Arrival] = [(event["d_original"], qty)]
    qty_now, date_now = event.get("qty_now"), event.get("date_now")
    if event.get("split_status") == "split" and qty_now is not None and date_now is not None:
        qty_later = event.get("qty_later")
        later_q = float(qty_later) if qty_later is not None else max(qty - float(qty_now), 0.0)
        later_d = (event.get("date_later") or event["new_date"]) + shift
        return [(date_now + shift, float(qty_now)), (later_d, later_q)], base
    return [(event["new_date"] + shift, qty)], base
