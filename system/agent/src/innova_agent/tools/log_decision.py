"""`log_decision`: append the planner's decision on an event to the decision log (the audit log
in the app). It records; it never sends, never changes a date.

The row is keyed by the event's stable `event_key` (given, or read from the event row), so it
stays attached to the same event when a later night renumbers `event_id`. It also stores the
event's PO line (given, or read from the same event row), so a reader can tell when a re-link
moved the event to another PO line after the decision (`context.po_line_changed`)."""

from innova_agent.tools.context import DecisionEntry, PoLineKey, ToolContext
from innova_agent.tools.models import LogDecisionInput, LogDecisionOutput

SOURCES = ("audit_log",)


def _event_key_and_po_line(
    ctx: ToolContext, inp: LogDecisionInput
) -> tuple[str | None, PoLineKey | None]:
    po = inp.po_line.key if inp.po_line is not None else None
    if inp.event_key is not None and po is not None:
        return inp.event_key, po
    event = ctx.data.event(inp.event_id)
    row_key = event.get("event_key") if event is not None else None
    key = inp.event_key if inp.event_key is not None else row_key
    # the id is the night's row number: take the PO line only from the row the key names
    if po is None and event is not None and event.get("n") is not None and key == row_key:
        a, s, n, r = (event.get(f) for f in ("a", "s", "n", "r"))
        po = (str(a or ""), str(s or ""), str(n), str(r or ""))
    return (str(key) if key is not None else None), po


def run(ctx: ToolContext, inp: LogDecisionInput) -> LogDecisionOutput:
    key, po_line = _event_key_and_po_line(ctx, inp)
    entry_id, logged_at = ctx.decisions.append(
        DecisionEntry(
            event_id=inp.event_id,
            event_key=key,
            po_line=po_line,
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
