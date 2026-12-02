# Step 4 · New date: when the delayed line really arrives: ship days, the partial split, and in
#   risk mode the supplier's p80 re-slip known as of the email date.
# Input -> output: event + EngineConfig + re-slip history -> the delayed and the baseline arrivals.
#   With WORKDAYS = on, the ship days are Italian working days (post-parity).
# Called by: steps/pipeline/impact_event.py, shared/engine/run.py, the expected_arrival and
#   impact tools.
"""Arrival of the delayed PO line, ported as is from the event loop of `build_impact_v0.py::main`.

Dates are `datetime.date`, missing = None. Kept on purpose for parity: the p80 re-slip is
truncated to an integer toward zero, and ship days are calendar days.

Post-parity (setting WORKDAYS, `EngineConfig.workdays`): with `on`, the ship days are added as
Italian working days (`steps.shared.workdays.add_working_days`) to each announced date; the re-slip
stays in calendar days. `off` (the default) = the reference exactly.

Post-parity (settings SHIP_DAYS and SHIP_DAYS_BY_SUPPLIER, `EngineConfig.ship_days` and
`ship_days_by_supplier`): a supplier listed in SHIP_DAYS_BY_SUPPLIER takes its own ship days; any
other supplier takes `ship_days` (3 in the reference and the app's SHIP_DAYS default: on 30 Nov
2026 it was 0, but the 2 Dec 2026 backtest found that 0 misses real late-customer delays; the
confirmation check keeps its own CONFIRMATION_SHIP_DAYS, 0).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from steps.shared.engine.schema import EngineConfig
from steps.shared.workdays import add_working_days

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
def parse_ship_days(text: str) -> tuple[tuple[str, int], ...]:
    """SHIP_DAYS_BY_SUPPLIER ("account:days,account:days", empty = none) -> sorted pairs with the
    account normalised upper(trim). Raises ValueError on a malformed entry or negative days."""
    out: dict[str, int] = {}
    for part in (p.strip() for p in text.split(",")):
        if not part:
            continue
        account, sep, days = part.partition(":")
        if not sep or not account.strip() or not days.strip().isdigit():
            raise ValueError("SHIP_DAYS_BY_SUPPLIER: each entry is account:days, days >= 0")
        out[account.strip().upper()] = int(days)
    return tuple(sorted(out.items()))


# Step 4 · New date:
def ship_days_for(event: Row, cfg: EngineConfig) -> int:
    """The supplier's own ship days when SHIP_DAYS_BY_SUPPLIER lists it, else `cfg.ship_days`."""
    if cfg.ship_days_by_supplier:
        supplier = str(event.get("po_supplier") or "").strip().upper()
        for account, days in cfg.ship_days_by_supplier:
            if account == supplier:
                return days
    return cfg.ship_days


# Step 4 · New date:
def arrival_shift(event: Row, cfg: EngineConfig, slip: Reslip | None) -> timedelta:
    """Calendar days added to every announced date (the reference, WORKDAYS = off): ship days
    (date_kind = ship) plus the p80 re-slip in risk mode. `arrival_date` also covers `on`."""
    ship = ship_days_for(event, cfg)
    shift = timedelta(days=ship) if event["date_kind"] == "ship" else timedelta(0)
    return shift + _reslip_shift(cfg, slip)


# Step 4 · New date:
def _reslip_shift(cfg: EngineConfig, slip: Reslip | None) -> timedelta:
    if cfg.arrival != "risk" or slip is None:
        return timedelta(0)
    use_supplier = slip.supplier_p80 is not None and slip.supplier_n >= cfg.reslip_min_events
    p80 = slip.supplier_p80 if use_supplier else slip.all_p80
    # reference: int() truncates the p80 toward zero; negative re-slips add nothing
    return timedelta(days=max(int(p80), 0)) if p80 is not None else timedelta(0)


# Step 4 · New date:
def arrival_date(announced: date, event: Row, cfg: EngineConfig, slip: Reslip | None) -> date:
    """Arrival of one announced date: + ship days (date_kind = ship; Italian working days with
    WORKDAYS = on, else calendar days) + the p80 re-slip in risk mode (calendar days)."""
    if cfg.workdays == "on" and event["date_kind"] == "ship":
        return add_working_days(announced, ship_days_for(event, cfg)) + _reslip_shift(cfg, slip)
    return announced + arrival_shift(event, cfg, slip)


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
    base: list[Arrival] = [(event["d_original"], qty)]
    qty_now, date_now = event.get("qty_now"), event.get("date_now")
    if event.get("split_status") == "split" and qty_now is not None and date_now is not None:
        qty_later = event.get("qty_later")
        later_q = float(qty_later) if qty_later is not None else max(qty - float(qty_now), 0.0)
        later_d = arrival_date(event.get("date_later") or event["new_date"], event, cfg, slip)
        return [
            (arrival_date(date_now, event, cfg, slip), float(qty_now)),
            (later_d, later_q),
        ], base
    return [(arrival_date(event["new_date"], event, cfg, slip), qty)], base
