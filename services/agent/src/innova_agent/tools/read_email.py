"""`read_email`: the delay events of one email as the engine sees them (no body: the contract has
none). With `as_of`, an email sent after it is refused (`AsOfError`)."""

from innova_agent.tools._common import event_record, same_email
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ReadEmailInput, ReadEmailOutput

SOURCES = ("delay_events", "po_lines")


def run(ctx: ToolContext, inp: ReadEmailInput) -> ReadEmailOutput:
    rows = ctx.data.delay_events(inp.email_id, inp.as_of)
    if not rows:
        raise LookupError(f"email {inp.email_id}: no delay events")
    events = [e for e in ctx.data.events() if same_email(e, inp.email_id)]
    return ReadEmailOutput(
        as_of=min(r["sent_date"] for r in rows),
        sources=SOURCES,
        email_id=inp.email_id,
        events=tuple(event_record(e) for e in events),
    )
