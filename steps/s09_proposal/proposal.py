# Step 9 · Proposal: the action for one event (accept, ask_partial, chase_and_reconfirm_customers,
#   chase) with its reason and partial quantity, and the event summary row with the priority.
# Input -> output: level-1 rows + impact_links rows of one event -> one impact_events row.
# Called by: steps/pipeline/impact_event.py; shared/engine/invariants.py (NO_HIT_URGENCY_DAYS).
#   The value of the delay comes from steps/s09_proposal/value.py.
"""Proposal and priority, ported as is from the event loop of `build_impact_v0.py::main`.

Priority = (1 + customer lines late) x (1 + max delay days) / days to the earliest hit need."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from steps.s04_new_date.arrival import Row, event_qty
from steps.s09_proposal.value import value_customers_late, value_po_delayed
from steps.shared.engine.schema import IMPACT_EVENT_COLUMNS

NO_HIT_URGENCY_DAYS = 999
NO_DEMAND_REASON = "No open demand for this item in the next 120 days."
ACCEPT_REASON = "Stock-independent check: other supply covers every need before the new date."
CHASE_REASON = "Production would be delayed but customer dates still hold."
_EVENT_KEYS = tuple(c for c, _ in IMPACT_EVENT_COLUMNS)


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
        # post-parity: the largest link delay in Italian working days (not in the priority)
        "max_delay_working_days": max((int(r["delay_working_days"]) for r in out_links), default=0),
        # post-parity: value of the delay (not in the proposal, urgency or priority)
        "value_customers_late": value_customers_late(out_links),
        "value_po_delayed": value_po_delayed(event, event_qty(event)),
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
        max_delay_working_days=0,
        value_customers_late=0.0,
        value_po_delayed=value_po_delayed(event, event_qty(event)),
    )
    return row
