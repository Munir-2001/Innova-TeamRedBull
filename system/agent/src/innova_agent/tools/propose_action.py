"""`propose_action`: the action is the reference engine's proposal (never recomputed); the
urgency comes from step 9's rules (`steps/s09_proposal/urgency.py`, the 30 Oct note). No data is
read. The `trace` lists the rules that fired, for the assistant's "why"."""

from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    ProposeActionInput,
    ProposeActionOutput,
    StockAndSupplyOutput,
)
from steps.s09_proposal.urgency import urgency as step_urgency

SOURCES: tuple[str, ...] = ()
STOCK_UNKNOWN = "stock unknown: worst case"


def stock_trace(supply: StockAndSupplyOutput) -> list[str]:
    """The stock line of the trace. STOCK_MODE=off (no note): only "unknown", as before. On: the
    balance and its day, always labelled an estimate, or why it is unknown."""
    if supply.stock_note is None:
        return [] if supply.stock_known else [STOCK_UNKNOWN]
    if not supply.stock_known or supply.stock_on_hand is None or supply.stock_day is None:
        return [f"{STOCK_UNKNOWN} ({supply.stock_note})"]
    day = supply.stock_day.isoformat()
    if supply.stock_on_hand < 0:
        return [
            f"stock on hand: negative, counted as 0 (our estimate, balance of {day})",
            *_basis(supply),
        ]
    line = f"stock on hand: {supply.stock_on_hand:g} (our estimate, balance of {day})"
    if supply.stock_overdue_qty or supply.stock_overlap_qty:
        line += f"; after overdue needs: {supply.stock or 0:g}"
    return [line, *_basis(supply)]


def _basis(supply: StockAndSupplyOutput) -> list[str]:
    """How the known reading was made (backfilled, the PO line's item, the overlap rules)."""
    return [f"stock basis: {supply.stock_basis}"] if supply.stock_basis else []


def run(ctx: ToolContext, inp: ProposeActionInput) -> ProposeActionOutput:
    summary = inp.impact.summary
    urgency, trace = step_urgency(inp)
    if inp.supply is not None:
        trace.extend(stock_trace(inp.supply))
    trace.append(f"action from reference proposal: {summary.proposal}")
    return ProposeActionOutput(
        as_of=inp.impact.as_of,
        sources=SOURCES,
        event_id=inp.impact.event_id,
        action=summary.proposal,
        urgency=urgency,
        reason=summary.reason,
        partial_qty=summary.partial_qty,
        partial_by=summary.partial_by,
        priority=summary.priority,
        trace=tuple(trace),
    )
