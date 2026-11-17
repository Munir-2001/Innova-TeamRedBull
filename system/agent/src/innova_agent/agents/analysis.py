"""`AnalysisAgent`: the assistant model loop (`assistant/llm_loop.run_llm`) as an agent.

`run_llm` keeps everything it does today (read-only tools, limits, scope and numbers checks, the
named fallbacks to the rules answer). The agent adds the bookkeeping: one `AgentResult` with the
provider, model, cloud flag, consent reference, tool names and token counts, for the audit hook.
An error that escapes the loop also ends in the rules answer (`fallback_reason`
`agent_error`).
"""

import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from innova_agent.agents.base import AgentAudit, AgentResult, AgentSpec, BaseAgent, Clock, Source
from innova_agent.assistant.answer import answer
from innova_agent.assistant.llm_loop import READ_ONLY_TOOLS, LoopLimits, run_llm
from innova_agent.assistant.models import AssistantAnswer
from innova_agent.assistant.router import Language
from innova_agent.pipeline.models import DayItem
from innova_agent.tools.context import ToolContext, ToolTrace
from steps.shared.llm.provider import ChatProvider

Guard = Callable[[], AbstractContextManager[Any]]


def analysis_spec(limits: LoopLimits | None = None) -> AgentSpec:
    return AgentSpec(name="analysis", tools=READ_ONLY_TOOLS, limits=limits or LoopLimits())


@dataclass(frozen=True)
class AnalysisInput:
    """One planner question on one day item (the arguments of `run_llm`)."""

    ctx: ToolContext
    item: DayItem
    question: str
    as_of: date | None = None
    lang: Language = "en"
    guard: Guard = field(default=nullcontext)


class AnalysisAgent(BaseAgent[AnalysisInput, AssistantAnswer]):
    def __init__(
        self,
        provider: ChatProvider,
        limits: LoopLimits | None = None,
        audit: AgentAudit | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        super().__init__(analysis_spec(limits), provider, audit, clock)
        self.chat = provider

    def _run(self, inp: AnalysisInput) -> AssistantAnswer:
        return run_llm(
            inp.ctx,
            inp.item,
            inp.question,
            self.chat,
            self.spec.limits,
            as_of=inp.as_of,
            clock=self._clock,
            guard=inp.guard,
            lang=inp.lang,
        )

    def _fallback(self, inp: AnalysisInput, reason: str) -> AssistantAnswer:
        day = inp.as_of or inp.item.as_of
        with inp.guard():
            rules = answer(inp.ctx, inp.item, inp.question, as_of=day, lang=inp.lang)
        return rules.model_copy(update={"fallback_reason": reason, "model": self.chat.model})

    def _describe(self, out: AssistantAnswer) -> tuple[Source, str | None, tuple[str, ...]]:
        return out.source, out.fallback_reason, tuple(c.name for c in out.tools_called)

    def _traces(self, inp: AnalysisInput) -> tuple[ToolTrace, ...]:
        return tuple(inp.ctx.traces)

    def entity_id(self, inp: AnalysisInput) -> str:
        return inp.item.event_key


RULES_PROVIDER = "none"  # the rules answer: no provider, no model


def rules_result(
    out: AssistantAnswer, traces: tuple[ToolTrace, ...], duration_ms: int
) -> AgentResult[AssistantAnswer]:
    """The bookkeeping of a rules answer (no model asked: `ASSISTANT_MODE=rules`, no provider, or
    an explicit what-if), so the panel writes the same one audit row on either path."""
    return AgentResult(
        agent="analysis",
        output=out,
        source=out.source,
        fallback_reason=out.fallback_reason,
        provider=RULES_PROVIDER,
        model=RULES_PROVIDER,
        cloud=False,
        consent=None,
        tools_called=tuple(c.name for c in out.tools_called),
        calls=0,
        input_tokens=0,
        output_tokens=0,
        duration_ms=duration_ms,
        traces=traces,
    )
