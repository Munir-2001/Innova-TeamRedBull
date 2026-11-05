# Step 5 · Stock and other supply: the per-event impact loop: arrival (step 4), allocation with and
#   without the delay (step 5), new completions up the BOM (step 6), customer slack (step 7),
#   proposal and priority (step 9).
# Input -> output: event + supply_demand_links + other supply -> impact_links rows + one
#   impact_events row.
# Called by: shared/engine/run.py (run_reference), shared/data/contract_data.py, the impact tool.
"""Per-event impact, ported as is from the event loop of `build_impact_v0.py::main`.

Rows are plain dicts keyed by the column names in `schema.py` (links in, impact rows out),
dates are `datetime.date`, missing = None. Stock is unknown = 0: only supply arrivals count.
"""

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from steps.s05_stock_and_other_supply.allocate import allocate
from steps.s07_customer_orders.margin import NO_TERMS, MarginTerms, apply_t2
from steps.shared.engine.schema import IMPACT_EVENT_COLUMNS, IMPACT_LINK_COLUMNS, EngineConfig

Row = dict[str, Any]
Arrival = tuple[date, float]
History = tuple[str, date, date | None]  # (po_supplier, new_date, d_received)

RESLIP_QUANTILE = 0.8
NO_HIT_URGENCY_DAYS = 999
NO_DEMAND_REASON = "No open demand for this item in the next 120 days."
ACCEPT_REASON = "Stock-independent check: other supply covers every need before the new date."
CHASE_REASON = "Production would be delayed but customer dates still hold."
SKIP_SLACK_SOURCES = ("already_shipped", "none")
_LINK_KEYS = tuple(c for c, _ in IMPACT_LINK_COLUMNS)
_EVENT_KEYS = tuple(c for c, _ in IMPACT_EVENT_COLUMNS)
_PASSTHROUGH = tuple(
    k for k in _LINK_KEYS if k not in {"event_id", "delay_days", "hit", "t2_days", "t2_source"}
)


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


# Step 5 · Stock and other supply:
def impact_event(
    event: Row,
    links: list[Row],
    other: list[Arrival],
    cfg: EngineConfig,
    slip: Reslip | None = None,
    margin: MarginTerms = NO_TERMS,
) -> tuple[list[Row], Row]:
    """One event -> (impact_link rows, impact_event row). `other` = the item's other open PO
    lines (arrival, qty); `links` = the event's supply_demand_links rows; `slip` = the
    supplier's re-slip known at as_of (risk mode), see `reslip`; `margin` = the families and
    T2 terms the post-parity margin step reads (`cfg.margin_t2`, see `reference.margin`)."""
    event_id, as_of = event["event_id"], event["as_of"]
    if not links:
        return [], _no_demand_row(event)
    delayed, base = delayed_arrivals(event, cfg, slip)
    new_arr = event["new_date"] + arrival_shift(event, cfg, slip)
    horizon_end = as_of + timedelta(days=cfg.cover_horizon_days)
    d1 = _level1(links, other + delayed, other + base, horizon_end)
    rows = d1 + _propagate(links, d1)
    out_links = [_link_row(event_id, r, cfg, margin) for r in rows]
    proposal = _proposal(d1, out_links, event_qty(event), new_arr)
    return out_links, _event_row(event, out_links, d1, proposal)


# ---- level 1: allocation with and without the delay -----------------------------------------


DEMAND_ORDER = ("need_date", "level", "pa", "ps", "pn", "pr", "ca", "cn", "cr")
"""Allocation order of the level-1 / BOM demands (2 Nov, agreed with silver for parity: the
reference re-runs with the same rule). Nulls sort last. Supplies are ordered by (date, qty)."""


# Step 5 · Stock and other supply:
def demand_order(row: Row) -> tuple[tuple[bool, Any], ...]:
    return tuple((row[c] is None, row[c]) for c in DEMAND_ORDER)


# Step 5 · Stock and other supply:
def _level1(
    links: list[Row], new: list[Arrival], base: list[Arrival], horizon_end: date
) -> list[Row]:
    d1 = [
        dict(r)
        for r in links
        if (r["level"] == 1 or r["demand_source"] == "bom") and r["need_date"] is not None
    ]
    demands = sorted(
        ((k, r["need_date"], float(r["qty_needed"] or 0)) for k, r in enumerate(d1)),
        key=lambda x: (*demand_order(d1[x[0]]), x[0]),
    )
    cov_new, cov_base = allocate(demands, new), allocate(demands, base)
    for k, r in enumerate(d1):
        r["cover_new"], r["cover_base"] = cov_new[k], cov_base[k]
        short_new = _short_days(r["cover_new"], r["need_date"], horizon_end)
        short_base = _short_days(r["cover_base"], r["need_date"], horizon_end)
        r["delay_days"] = max(short_new - short_base, 0)
        r["new_completion"] = _new_completion(r)
    return d1


# Step 5 · Stock and other supply:
def _short_days(cover: date | None, need: date, horizon_end: date) -> int:
    return max(((cover if cover is not None else horizon_end) - need).days, 0)


# Step 6 · Production orders:
def _new_completion(row: Row) -> date | None:
    plan_end = row["d_plan_end"]
    return plan_end + timedelta(days=int(row["delay_days"])) if plan_end is not None else None


# ---- levels 2..max: a parent is late by the child's overshoot minus the baseline -------------


# Step 6 · Production orders:
def _propagate(links: list[Row], d1: list[Row]) -> list[Row]:
    out: list[Row] = []
    prev = d1
    max_level = max((r["level"] for r in links), default=1)
    for level in range(2, max_level + 1):
        cur = [dict(r) for r in links if r["level"] == level and r["demand_source"] == "as_built"]
        if not cur:
            break
        late_by_item: dict[str, list[tuple[date, date]]] = defaultdict(list)
        for p in prev:
            if p["prod_item"] is not None and p["new_completion"] is not None:
                late_by_item[p["prod_item"]].append((p["new_completion"], p["d_plan_end"]))
        for r in cur:
            r["delay_days"] = _parent_extra(late_by_item.get(r["need_item"], []), r["need_date"])
            r["cover_new"], r["cover_base"] = None, None
            r["new_completion"] = _new_completion(r)
        out.extend(cur)
        prev = cur
    return out


# Step 6 · Production orders:
def _parent_extra(children: list[tuple[date, date]], need: date | None) -> int:
    best = 0
    if need is None:
        return best
    for new_completion, plan_end in children:
        extra = max((new_completion - need).days, 0) - max((plan_end - need).days, 0)
        best = max(best, extra)
    return best


# ---- slack and output rows --------------------------------------------------------------------


# Step 7 · Customer orders:
def _customer_slack(row: Row) -> int | None:
    due, nc, src = row["customer_due"], row["new_completion"], row["demand_source"]
    skip = row["customer_link_source"] in SKIP_SLACK_SOURCES
    if due is None or (nc is None and src != "bom") or skip:
        return None
    if src == "bom":
        return -int(row["delay_days"])
    return int((due - nc).days)


# Step 7 · Customer orders:
def _link_row(event_id: Any, row: Row, cfg: EngineConfig, margin: MarginTerms) -> Row:
    out: Row = {k: row.get(k) for k in _PASSTHROUGH}
    out["event_id"] = event_id
    out["delay_days"] = int(row["delay_days"])
    # post-parity (#7): the reference slack minus T2; `margin_t2 = off` leaves it unchanged
    out["customer_slack"], out["t2_days"], out["t2_source"] = apply_t2(
        _customer_slack(row), row, cfg.margin_t2, margin
    )
    out["hit"] = row["delay_days"] > 0
    return {k: out[k] for k in _LINK_KEYS}


# ---- proposal, priority, event summary --------------------------------------------------------


# Step 9 · Proposal:
@dataclass(frozen=True)
class Proposal:
    proposal: str
    reason: str
    partial_qty: float | None
    partial_by: date | None


# Step 9 · Proposal:
def _late_lines(out_links: list[Row]) -> list[Row]:
    return [r for r in out_links if r["hit"] and (r["customer_slack"] or 0) < 0]


# Step 9 · Proposal:
def _customer_line_keys(rows: list[Row]) -> set[tuple[Any, Any, Any]]:
    return {(r["ca"], r["cn"], r["cr"]) for r in rows}


# Step 9 · Proposal:
def _prod_order_keys(rows: list[Row]) -> set[tuple[Any, Any]]:
    return {(r["pa"], r["pn"]) for r in rows if r["demand_source"] == "as_built"}


# Step 9 · Proposal:
def _proposal(d1: list[Row], out_links: list[Row], qty: float, new_arr: date) -> Proposal:
    hit = [r for r in out_links if r["hit"]]
    neg = _late_lines(out_links)
    urgent = [r for r in d1 if r["delay_days"] > 0 and r["need_date"] < new_arr]
    partial_qty = sum(float(r["qty_needed"] or 0) for r in urgent) if urgent else None
    partial_by = min(r["need_date"] for r in urgent) if urgent else None
    if not hit:
        return Proposal("accept", ACCEPT_REASON, partial_qty, partial_by)
    if partial_qty is not None and partial_by is not None and 0 < partial_qty < qty and neg:
        reason = (
            f"{len(urgent)} needs before the new date; a partial delivery of {partial_qty:g} by "
            f"{partial_by.isoformat()} would protect them."
        )
        return Proposal("ask_partial", reason, partial_qty, partial_by)
    if neg:
        reason = f"{len(_customer_line_keys(neg))} customer lines would ship late."
        return Proposal("chase_and_reconfirm_customers", reason, partial_qty, partial_by)
    return Proposal("chase", CHASE_REASON, partial_qty, partial_by)


# Step 9 · Proposal:
def _event_row(event: Row, out_links: list[Row], d1: list[Row], proposal: Proposal) -> Row:
    as_of = event["as_of"]
    hit = [r for r in out_links if r["hit"]]
    neg = _late_lines(out_links)
    n_neg = len(_customer_line_keys(neg))
    # reference: `int(A.delay_days.max())` raises on an event whose links all lack a need date
    max_delay = max((int(r["delay_days"]) for r in out_links), default=0)
    urg_days = NO_HIT_URGENCY_DAYS
    if hit:
        urg_days = max((min(r["need_date"] for r in hit) - as_of).days, 1)
    row: Row = {
        "event_id": event["event_id"],
        "as_of": as_of,
        "item": event["item"],
        "demands": len(out_links),
        "demands_hit": len(hit),
        "prod_orders_hit": len(_prod_order_keys(hit)),
        "customer_lines_hit": n_neg,
        "customers_hit": len({r["customer"] for r in neg if r["customer"] is not None}),
        "short_qty": sum(float(r["qty_needed"] or 0) for r in d1 if r["delay_days"] > 0),
        "worst_slack": int(min(r["customer_slack"] for r in neg)) if n_neg else None,
        "earliest_due_hit": min(r["customer_due"] for r in neg) if n_neg else None,
        "max_delay_days": max_delay,
        "proposal": proposal.proposal,
        "reason": proposal.reason,
        "partial_qty": proposal.partial_qty,
        "partial_by": proposal.partial_by,
        "priority": round((1 + n_neg) * (1 + max_delay) / urg_days, 3),
    }
    return {k: row[k] for k in _EVENT_KEYS}


# Step 9 · Proposal:
def _no_demand_row(event: Row) -> Row:
    row: Row = dict.fromkeys(_EVENT_KEYS)
    row.update(
        event_id=event["event_id"],
        as_of=event["as_of"],
        item=event["item"],
        demands=0,
        demands_hit=0,
        prod_orders_hit=0,
        customer_lines_hit=0,
        customers_hit=0,
        short_qty=0.0,
        max_delay_days=0,
        proposal="accept",
        reason=NO_DEMAND_REASON,
        priority=0.0,
    )
    return row
