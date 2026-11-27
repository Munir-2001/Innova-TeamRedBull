"""`ReplyAgent`: the suggested reply to an order confirmation (`tools/draft_confirmation_reply`) as
the Email agent.

Same agent name, provider and consent guard as the delay draft (`agents/email.py`:
`email_provider` = `AGENT_EMAIL_PROVIDER`, else `LLM_PROVIDER`; a cloud refusal gives the
template; the fake provider gives the template too, with `fake_provider` as the reason). The
model only rewords the template built from the deterministic reply plan; it picks
nothing and changes no number. One `AgentResult` of names and counts (language, asks, source,
refused / fallback reason; never the reply text) for the audit hook, keyed by the confirmation
id. An error that escapes the tool ends in the plain template.
"""

import time
from dataclasses import dataclass
from typing import Any

from innova_agent.agents.base import AgentAudit, BaseAgent, Clock, Source
from innova_agent.agents.email import TemplateOnly, email_spec
from innova_agent.tools import draft_confirmation_reply as tool
from innova_agent.tools.draft_confirmation_reply import ReplyDraft
from innova_agent.tools.models import Language
from steps.s09_proposal.confirmation_plan import ReplyPlan
from steps.shared.llm.provider import FakeProvider, LLMProvider

REPLY_TOOL = "draft_confirmation_reply"
REPLY_ENTITY = "confirmation"
FAKE_PROVIDER = "fake_provider"


@dataclass(frozen=True)
class ReplyInput:
    plan: ReplyPlan
    language: Language


class ReplyAgent(BaseAgent[ReplyInput, ReplyDraft]):
    def __init__(
        self,
        provider: LLMProvider,
        audit: AgentAudit | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        super().__init__(email_spec(), provider, audit, clock)
        # the fake provider only echoes: say so, the reply is the plain template
        self.llm: LLMProvider = (
            TemplateOnly(FAKE_PROVIDER) if isinstance(provider, FakeProvider) else provider
        )

    def _run(self, inp: ReplyInput) -> ReplyDraft:
        out = tool.run(self.llm, inp.plan, inp.language)
        if isinstance(self.llm, TemplateOnly) and out.drafted:
            return out.model_copy(update={"fallback_reason": self.llm.reason})
        return out

    def _fallback(self, inp: ReplyInput, reason: str) -> ReplyDraft:
        out = tool.run(TemplateOnly(reason), inp.plan, inp.language)
        return out.model_copy(update={"fallback_reason": reason}) if out.drafted else out

    def _describe(self, out: ReplyDraft) -> tuple[Source, str | None, tuple[str, ...]]:
        return out.source, out.fallback_reason, (REPLY_TOOL,)

    def _details(self, inp: ReplyInput, out: ReplyDraft) -> dict[str, Any]:
        return {
            "language": inp.language,
            "drafted": out.drafted,
            "refused_reason": out.refused_reason,
            "asks": [a.ask for a in inp.plan.asks],
            "urgency": inp.plan.urgency,
        }

    def entity_id(self, inp: ReplyInput) -> str:
        return inp.plan.id
