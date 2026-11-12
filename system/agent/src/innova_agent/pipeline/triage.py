# Step 3 · PO line: the day's emails -> their delay events and linked PO lines, with the lowest
#   link confidence.
# Input -> output: ChainData + as_of -> TriageItem per email.
# Called by: pipeline/run.py (run_daily_triage).
"""Flow (1), triage (docs/reference/agent-plan.md §4): the emails of the day -> their events and
links.

For each distinct email with an event sent on `as_of`: `read_email`, then `find_po_line`. The
link confidence of the email is the lowest of its candidates (high > medium > low; no candidate
= low): anything below high is listed for linking by hand and gets no draft."""

from datetime import date

from innova_agent.pipeline.calls import call
from innova_agent.pipeline.models import TRIAGE_TOOL_ORDER, TriageItem
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import Confidence, FindPoLineOutput, ReadEmailOutput
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE
from steps.shared.data.base import ChainData

CONFIDENCE_ORDER: tuple[Confidence, ...] = ("high", "medium", "low")
"""Best first; the email takes the worst of its candidates."""


def emails_of_day(data: ChainData, as_of: date) -> list[str]:
    """Distinct email ids with an event sent on `as_of`, sorted (pseudo-events have no email)."""
    return sorted(
        {
            str(e["email_id"])
            for e in data.events()
            if e["as_of"] == as_of and int(e["event_id"]) < PREDICTED_EVENT_ID_BASE
        }
    )


def lowest_confidence(confidences: list[Confidence]) -> Confidence:
    """The worst of the candidates' confidences; no candidate means no line: `low`."""
    if not confidences:
        return "low"
    return max(confidences, key=CONFIDENCE_ORDER.index)


def triage_email(ctx: ToolContext, email_id: str, as_of: date) -> TriageItem:
    read = call(
        ctx, "read_email", {"email_id": email_id, "as_of": as_of.isoformat()}, ReadEmailOutput
    )
    found = call(
        ctx, "find_po_line", {"email_id": email_id, "as_of": as_of.isoformat()}, FindPoLineOutput
    )
    confidence = lowest_confidence([c.match_confidence for c in found.candidates])
    return TriageItem(
        email_id=email_id,
        as_of=as_of,
        event_ids=tuple(sorted(e.event_id for e in read.events)),
        link_confidence=confidence,
        link_by_hand=confidence != "high",
        tools_called=TRIAGE_TOOL_ORDER,
    )


def run_triage(ctx: ToolContext, as_of: date) -> list[TriageItem]:
    """Flow (1) for the day, sorted by email id."""
    return [triage_email(ctx, email_id, as_of) for email_id in emails_of_day(ctx.data, as_of)]
