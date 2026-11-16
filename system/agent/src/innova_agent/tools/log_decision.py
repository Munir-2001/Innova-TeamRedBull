"""`log_decision`: append the planner's decision on an event to the decision log (the audit log
in the app). It records; it never sends, never changes a date.

The row is keyed by the event's stable `event_key` (given, or read from the event row), so it
stays attached to the same event when a later night renumbers `event_id`."""

from innova_agent.tools.context import DecisionEntry, ToolContext
from innova_agent.tools.models import LogDecisionInput, LogDecisionOutput

SOURCES = ("audit_log",)


def _event_key(ctx: ToolContext, inp: LogDecisionInput) -> str | None:
    if inp.event_key is not None:
        return inp.event_key
    event = ctx.data.event(inp.event_id)
    key = event.get("event_key") if event is not None else None
    return str(key) if key is not None else None


def run(ctx: ToolContext, inp: LogDecisionInput) -> LogDecisionOutput:
    key = _event_key(ctx, inp)
    entry_id, logged_at = ctx.decisions.append(
        DecisionEntry(
            event_id=inp.event_id,
            event_key=key,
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
        event_key=key,
        entry_id=entry_id,
        logged_at=logged_at,
    )
