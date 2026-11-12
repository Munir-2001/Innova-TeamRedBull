"""`propose_action`: the action is the reference engine's proposal (never recomputed); the
urgency comes from step 9's rules (`steps/s09_proposal/urgency.py`, the 30 Oct note). No data is
read. The `trace` lists the rules that fired, for the assistant's "why"."""

from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ProposeActionInput, ProposeActionOutput
from steps.s09_proposal.urgency import urgency as step_urgency

SOURCES: tuple[str, ...] = ()


def run(ctx: ToolContext, inp: ProposeActionInput) -> ProposeActionOutput:
    summary = inp.impact.summary
    urgency, trace = step_urgency(inp)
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
