"""`EmailAgent`: the supplier draft (`tools/draft_supplier_email` through the registry) as an
agent.

The tool keeps everything it does today: the refusals (medium link, `accept`), the step-9
template, the provider's rewording, `check_rephrase` and the numbers check. The model only
rewords; it picks no tool and changes no number. The agent adds the provider choice
(`email_provider`: `AGENT_EMAIL_PROVIDER`, else `LLM_PROVIDER`, so with the new setting empty the
draft is the same as before) and one `AgentResult` of names and counts (language, source,
refused / fallback reason; never the draft text) for the audit hook. An error that escapes the
tool, or a cloud provider the guard refuses, ends in the plain template.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from innova_agent.agents.base import AgentAudit, AgentSpec, BaseAgent, Clock, Source
from innova_agent.agents.factory import provider_for
from innova_agent.config import Settings
from innova_agent.machine import CloudLockError
from innova_agent.tools import registry
from innova_agent.tools.context import ToolContext, ToolTrace
from innova_agent.tools.models import DraftSupplierEmailOutput, Language, ToolErrorOutput
from steps.shared.data.base import ChainData
from steps.shared.llm.provider import LLMProvider, ProviderStatus

log = logging.getLogger(__name__)

DRAFT_TOOL = "draft_supplier_email"
CLOUD_REFUSED = "cloud_refused"


def email_spec() -> AgentSpec:
    """No model-chosen tools: the code calls the draft tool, the model only rewords."""
    return AgentSpec(name="email", sends_email_text=True)


class TemplateOnlyError(RuntimeError):
    """Raised by `TemplateOnly.rephrase`: the tool then keeps its template."""


class TemplateOnly:
    """The template fallback as a provider: it declines every rewording, so the tool returns its
    template (still through the numbers check). `reason` replaces the tool's fallback reason."""

    model = "template"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def status(self) -> ProviderStatus:
        return ProviderStatus(True, self.model, True, "template only (no LLM calls)")

    def rephrase(self, text: str, language: str) -> str:
        raise TemplateOnlyError(self.reason)


def email_provider(settings: Settings) -> LLMProvider:
    """The Email agent's provider (`factory.provider_for("email")`). A cloud refusal is logged
    (names only) and gives the template: a misconfiguration must not break the draft, and nothing
    reaches the cloud."""
    try:
        return provider_for("email", settings)
    except CloudLockError as exc:
        log.warning("email agent: cloud refused, template", extra={"reason": str(exc)})
        return TemplateOnly(CLOUD_REFUSED)


@dataclass(frozen=True)
class EmailInput:
    """One draft request: the item's proposal, event and impact (dumped), the language, and the
    audit entity (the event_key)."""

    data: ChainData
    proposal: dict[str, Any]
    event: dict[str, Any]
    impact: dict[str, Any] | None
    language: Language
    event_key: str
    traces: list[ToolTrace] = field(default_factory=list)  # the registry's, hashes only


class EmailAgent(BaseAgent[EmailInput, BaseModel]):
    """Output: the tool's `DraftSupplierEmailOutput`, or its `ToolErrorOutput` on a bad payload
    (the API turns that into 422, as before)."""

    def __init__(
        self,
        provider: LLMProvider,
        audit: AgentAudit | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        super().__init__(email_spec(), provider, audit, clock)
        self.llm = provider

    def _payload(self, inp: EmailInput) -> dict[str, Any]:
        return {
            "proposal": inp.proposal,
            "event": inp.event,
            "impact": inp.impact,
            "language": inp.language,
        }

    def _call(self, inp: EmailInput, provider: LLMProvider) -> BaseModel:
        ctx = ToolContext(data=inp.data, provider=provider, traces=inp.traces)
        return registry.call(ctx, DRAFT_TOOL, self._payload(inp))

    def _run(self, inp: EmailInput) -> BaseModel:
        out = self._call(inp, self.llm)
        llm = self.llm
        if (
            isinstance(llm, TemplateOnly)
            and isinstance(out, DraftSupplierEmailOutput)
            and out.drafted
        ):
            return out.model_copy(update={"fallback_reason": llm.reason})
        return out

    def _fallback(self, inp: EmailInput, reason: str) -> BaseModel:
        out = self._call(inp, TemplateOnly(reason))
        if isinstance(out, DraftSupplierEmailOutput) and out.drafted:
            return out.model_copy(update={"fallback_reason": reason})
        return out

    def _describe(self, out: BaseModel) -> tuple[Source, str | None, tuple[str, ...]]:
        if isinstance(out, DraftSupplierEmailOutput):
            return out.source, out.fallback_reason, (DRAFT_TOOL,)
        reason = out.error if isinstance(out, ToolErrorOutput) else type(out).__name__
        return "none", reason, (DRAFT_TOOL,)

    def _details(self, inp: EmailInput, out: BaseModel) -> dict[str, Any]:
        draft = out if isinstance(out, DraftSupplierEmailOutput) else None
        return {
            "language": inp.language,
            "drafted": draft.drafted if draft is not None else False,
            "refused_reason": draft.refused_reason if draft is not None else None,
        }

    def _traces(self, inp: EmailInput) -> tuple[ToolTrace, ...]:
        return tuple(inp.traces)

    def entity_id(self, inp: EmailInput) -> str:
        return inp.event_key
