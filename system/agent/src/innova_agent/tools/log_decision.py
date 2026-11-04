"""`log_decision`: append the planner's decision on an event to the decision log (the audit log
in the app). It records; it never sends, never changes a date."""

from innova_agent.tools.context import DecisionEntry, ToolContext
from innova_agent.tools.models import LogDecisionInput, LogDecisionOutput

SOURCES = ("audit_log",)


def run(ctx: ToolContext, inp: LogDecisionInput) -> LogDecisionOutput:
    entry_id, logged_at = ctx.decisions.append(
        DecisionEntry(
            event_id=inp.event_id,
            proposal=inp.proposal,
            planner_action=inp.planner_action,
            reason=inp.reason,
            actor=inp.actor,
            as_of=inp.as_of,
        )
    )
    return LogDecisionOutput(
        as_of=inp.as_of,
        sources=SOURCES,
        event_id=inp.event_id,
        entry_id=entry_id,
        logged_at=logged_at,
    )
