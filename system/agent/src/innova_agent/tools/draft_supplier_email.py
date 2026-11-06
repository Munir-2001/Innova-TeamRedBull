"""`draft_supplier_email`: one draft to the supplier per action (`chase`, `ask_partial`,
`chase_and_reconfirm_customers`), in Italian or English. `accept` has no draft. The templates and
their facts are step 9's (`steps/s09_proposal/draft.py`).

Template first, then the provider's wording, then two checks:
- `drafting.check_rephrase`: a reworded text that loses or adds a number falls back to the template;
- `assistant.validate`: every number-bearing token of the final subject and body must come from the
  tool outputs the draft was built from (the proposal, the event, the impact) — the same numbers
  check as the assistant. A draft that fails it is refused, never shown.

Refused on a medium link (link by hand: a planner checks first) or an `accept`. Draft only: nothing
is sent, and no name appears: the supplier is addressed generically, and customers only as a count
of their order lines.

Facts, all from tool outputs: PO number and line, item, quantity, original date, announced date
(predicted items: none, the date is only our estimate), partial quantity and date, the number of
customer order lines hit, and our requested date = the earliest need date of a hit level-1 demand,
when it lies after the email date and before the new arrival (else the supplier is asked for the
earliest possible date). Dates are dd/mm/yyyy in both languages.
"""

from typing import Any

from innova_agent.assistant.validate import unknown_numbers
from innova_agent.drafting import check_rephrase
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    DraftSupplierEmailInput,
    DraftSupplierEmailOutput,
    EventRecord,
    ImpactOutput,
    ProposeActionOutput,
)
from steps.s09_proposal.draft import REFUSE_ACCEPT, po_number, render

SOURCES: tuple[str, ...] = ()
REFUSE_CONFIDENCE = "link confidence medium: link by hand"
REFUSE_NUMBERS = "numbers check failed"


def draft_numbers_unknown(
    text: str,
    proposal: ProposeActionOutput,
    event: EventRecord,
    impact: ImpactOutput | None,
) -> list[str]:
    """The assistant's numbers check on a draft: tokens no tool output holds (empty = passes).
    The order number is the event's PO line key in its display form, so it is allowed too."""
    outputs: list[Any] = [proposal, event, {"po_number": po_number(event)}]
    if impact is not None:
        outputs.append(impact)
    return unknown_numbers(text, outputs)


def _refused(inp: DraftSupplierEmailInput, reason: str) -> DraftSupplierEmailOutput:
    return DraftSupplierEmailOutput(
        as_of=inp.proposal.as_of,
        sources=SOURCES,
        event_id=inp.event.event_id,
        drafted=False,
        refused_reason=reason,
        subject="",
        body="",
        source="none",
        fallback_reason=None,
    )


def run(ctx: ToolContext, inp: DraftSupplierEmailInput) -> DraftSupplierEmailOutput:
    if inp.event.match_confidence != "high":
        return _refused(inp, REFUSE_CONFIDENCE)
    if inp.proposal.action == "accept":
        return _refused(inp, REFUSE_ACCEPT)
    subject, body = render(inp.proposal, inp.event, inp.language, inp.impact)
    text, source, fallback = body, "template", None
    try:
        reworded = ctx.provider.rephrase(body, inp.language)
    except Exception as exc:  # any provider failure -> the template, never a broken draft
        fallback = f"provider error: {type(exc).__name__}"
    else:
        fallback = check_rephrase(body, reworded)
        if fallback is None:
            text, source = reworded, "llm"
    if draft_numbers_unknown(f"{subject}\n{text}", inp.proposal, inp.event, inp.impact):
        return _refused(inp, REFUSE_NUMBERS)
    return DraftSupplierEmailOutput(
        as_of=inp.proposal.as_of,
        sources=SOURCES,
        event_id=inp.event.event_id,
        drafted=True,
        refused_reason=None,
        subject=subject,
        body=text,
        source=source,
        fallback_reason=fallback,
    )
