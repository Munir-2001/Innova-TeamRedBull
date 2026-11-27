"""`draft_confirmation_reply`: the suggested reply to an order confirmation, from its reply plan
(`steps/s09_proposal/confirmation_plan.py`), in Italian or English. The same steps as the delay
draft (`draft_supplier_email`), so there is one drafting style:

template (`steps/s09_proposal/confirmation_reply.py`) -> the provider's rewording ->
`drafting.check_rephrase` (a lost or new number keeps the template) -> the numbers check: every
number-bearing token of the subject and body must be in the plan's draft facts (order, lines,
items, quantities, prices, dates of the asks; never the engine's counts or slack). A draft that
fails it is refused, never shown.

Not in the tool registry (the assistant never calls it): the Confirmations API runs it through
the Email agent. Draft only: nothing is sent.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from innova_agent.assistant.validate import unknown_numbers
from innova_agent.drafting import check_rephrase
from innova_agent.tools.models import Language
from steps.s09_proposal.confirmation_plan import ReplyPlan, draft_facts
from steps.s09_proposal.confirmation_reply import render
from steps.shared.llm.provider import LLMProvider

REFUSE_NOTHING = "nothing to reply"
REFUSE_NUMBERS = "numbers check failed"


class ReplyDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    language: Language
    drafted: bool
    refused_reason: str | None
    subject: str
    body: str
    source: Literal["llm", "template", "none"]
    fallback_reason: str | None
    draft_only: Literal[True] = True


def reply_numbers_unknown(text: str, plan: ReplyPlan) -> list[str]:
    """Tokens of `text` the plan's draft facts do not hold (empty = passes)."""
    return unknown_numbers(text, [draft_facts(plan)])


def refused(language: Language, reason: str) -> ReplyDraft:
    return ReplyDraft(
        language=language,
        drafted=False,
        refused_reason=reason,
        subject="",
        body="",
        source="none",
        fallback_reason=None,
    )


def run(provider: LLMProvider, plan: ReplyPlan, language: Language) -> ReplyDraft:
    if not plan.replyable:
        return refused(language, REFUSE_NOTHING)
    subject, body = render(plan, language)
    text, source, fallback = body, "template", None
    try:
        reworded = provider.rephrase(body, language)
    except Exception as exc:  # any provider failure -> the template, never a broken draft
        fallback = f"provider error: {type(exc).__name__}"
    else:
        fallback = check_rephrase(body, reworded)
        if fallback is None:
            text, source = reworded, "llm"
    if reply_numbers_unknown(f"{subject}\n{text}", plan):
        return refused(language, REFUSE_NUMBERS)
    return ReplyDraft(
        language=language,
        drafted=True,
        refused_reason=None,
        subject=subject,
        body=text,
        source=source,
        fallback_reason=fallback,
    )
