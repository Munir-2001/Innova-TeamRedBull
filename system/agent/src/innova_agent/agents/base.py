"""`BaseAgent`: the thin policy and bookkeeping layer around the existing LLM code
(plan-haiku-agents §3.4). The loop, limits, scope check, numbers check and fallbacks stay where
they are (`assistant/llm_loop.py`, `steps/s09_proposal/draft.py`, ...); an agent only fixes its
tool list, runs the wrapped code, falls back on an error, and reports one `AgentResult` of
counts and names (no prompt, reply or email text) to its audit hook.
"""

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.assistant.llm_loop import LoopLimits, model_tools
from innova_agent.machine import AgentName
from innova_agent.tools import registry
from steps.shared.llm.haiku import HaikuProvider, ProviderUsage

log = logging.getLogger(__name__)

Source = Literal["llm", "rules", "template", "fake"]
Clock = Callable[[], float]


class NamedModel(Protocol):
    """What every provider has in common (fake, Ollama, Haiku, scripted)."""

    model: str


@dataclass(frozen=True)
class AgentSpec:
    """What an agent may do. `tools`: the names the model is offered (from `registry.TOOLS`);
    an unknown name fails at construction."""

    name: AgentName
    tools: tuple[str, ...] = ()
    limits: LoopLimits = field(default_factory=LoopLimits)
    sends_email_text: bool = False

    def __post_init__(self) -> None:
        unknown = [name for name in self.tools if name not in registry.TOOLS]
        if unknown:
            raise ValueError(f"agent {self.name}: unknown tools {', '.join(unknown)}")


@dataclass(frozen=True)
class AgentResult[Out]:
    """One agent run: the output and its bookkeeping (counts, names, never text)."""

    agent: AgentName
    output: Out
    source: Source
    fallback_reason: str | None
    provider: str
    model: str
    cloud: bool
    consent: str | None
    tools_called: tuple[str, ...]
    calls: int
    input_tokens: int
    output_tokens: int
    duration_ms: int

    def audit_details(self) -> dict[str, Any]:
        """The `audit_log.details` of this run: everything but the output."""
        return {
            "agent": self.agent,
            "provider": self.provider,
            "model": self.model,
            "cloud": self.cloud,
            "consent": self.consent,
            "source": self.source,
            "fallback_reason": self.fallback_reason,
            "tools_called": list(self.tools_called),
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "duration_ms": self.duration_ms,
        }


class AgentAudit(Protocol):
    def record(self, result: AgentResult[Any], entity_id: str) -> None: ...


@dataclass
class MemoryAgentAudit:
    """Keeps the audit rows in memory (tests, evals)."""

    rows: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def record(self, result: AgentResult[Any], entity_id: str) -> None:
        self.rows.append((entity_id, result.audit_details()))


@dataclass
class DbAgentAudit:
    """One append-only `audit_log` row per run: action `agent_run`, entity the event key."""

    session: Session
    actor: str

    def record(self, result: AgentResult[Any], entity_id: str) -> None:
        audit.record(
            self.session,
            actor=self.actor,
            action="agent_run",
            entity_type="event",
            entity_id=entity_id,
            details=result.audit_details(),
        )


def _usage(provider: object) -> ProviderUsage:
    usage = getattr(provider, "usage", None)
    if isinstance(usage, ProviderUsage):
        return ProviderUsage(usage.calls, usage.input_tokens, usage.output_tokens)
    return ProviderUsage()


class BaseAgent[In, Out](ABC):
    """`run(inp)` is fixed: time it, call `_run`, on any error call `_fallback`, read the
    provider's counts, record the result. Subclasses wrap existing code in `_run`."""

    def __init__(
        self,
        spec: AgentSpec,
        provider: NamedModel,
        audit: AgentAudit | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self.spec = spec
        self.provider = provider
        self.audit = audit
        self._clock = clock

    def tool_schemas(self) -> list[dict[str, Any]]:
        """The model's tool list, from this agent's spec (read-only tools only)."""
        return model_tools(self.spec.tools)

    def run(self, inp: In) -> AgentResult[Out]:
        started = self._clock()
        before = _usage(self.provider)
        try:
            out = self._run(inp)
        except Exception as exc:  # any failure of the wrapped code -> the agent's fallback
            log.warning(
                "agent fallback", extra={"agent": self.spec.name, "error": type(exc).__name__}
            )
            out = self._fallback(inp, "agent_error")
        after = _usage(self.provider)
        source, reason, tools = self._describe(out)
        cloud = self.provider if isinstance(self.provider, HaikuProvider) else None
        result = AgentResult(
            agent=self.spec.name,
            output=out,
            source=source,
            fallback_reason=reason,
            provider=type(self.provider).__name__,
            model=self.provider.model,
            cloud=cloud is not None,
            consent=cloud.clearance.consent if cloud is not None else None,
            tools_called=tools,
            calls=after.calls - before.calls,
            input_tokens=after.input_tokens - before.input_tokens,
            output_tokens=after.output_tokens - before.output_tokens,
            duration_ms=round((self._clock() - started) * 1000),
        )
        if self.audit is not None:
            self.audit.record(result, self.entity_id(inp))
        return result

    @abstractmethod
    def _run(self, inp: In) -> Out: ...

    @abstractmethod
    def _fallback(self, inp: In, reason: str) -> Out: ...

    @abstractmethod
    def _describe(self, out: Out) -> tuple[Source, str | None, tuple[str, ...]]:
        """(source, fallback reason, names of the tools called) of an output."""

    @abstractmethod
    def entity_id(self, inp: In) -> str:
        """The audit entity of a run (the event key)."""
