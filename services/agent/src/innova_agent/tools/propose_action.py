"""`propose_action`: the action is the reference engine's proposal (never recomputed); the
urgency follows the 30 Oct note (CLAUDE.md): High = a customer is late, Medium = production is hit
but customers hold, or the supplier score is poor, Low = covered / no demand. No data is read.
The `trace` lists the rules that fired, for the assistant's "why"."""

from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ProposeActionInput, ProposeActionOutput, Urgency

SOURCES: tuple[str, ...] = ()
POOR_SUPPLIER_LATE_SHARE = 0.5
"""Late share at or above which a supplier counts as poor. Innova sets the thresholds."""


def _urgency(inp: ProposeActionInput) -> tuple[Urgency, list[str]]:
    s = inp.impact.summary
    if s.customer_lines_hit > 0:
        return "High", [f"customer lines late: {s.customer_lines_hit} -> High"]
    if s.demands_hit > 0:
        return "Medium", [f"production hit, customers hold: {s.demands_hit} demands -> Medium"]
    share = inp.supplier.late_share if inp.supplier is not None else None
    if share is not None and share >= POOR_SUPPLIER_LATE_SHARE and s.demands > 0:
        return "Medium", [
            f"supplier late share {share:.2f} >= {POOR_SUPPLIER_LATE_SHARE:.2f} "
            f"with {s.demands} demands -> Medium"
        ]
    return "Low", ["no demand hit -> Low" if s.demands > 0 else "no demand -> Low"]


def run(ctx: ToolContext, inp: ProposeActionInput) -> ProposeActionOutput:
    summary = inp.impact.summary
    urgency, trace = _urgency(inp)
    if inp.supply is not None and not inp.supply.stock_known:
        trace.append("stock unknown: worst case")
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
