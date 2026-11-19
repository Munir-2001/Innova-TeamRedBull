"""`provider_for(agent, settings)`: the one place an agent's provider is chosen and the only
place the cloud provider is built.

The choice is the agent's setting (`AGENT_INTAKE_PROVIDER`, `AGENT_ANALYSIS_PROVIDER`,
`AGENT_EMAIL_PROVIDER`), else `LLM_PROVIDER`, so with the new settings empty everything behaves as
before. `haiku` goes through the cloud guard (`machine.cloud_clearance`): no consent reference,
an agent the consent does not cover, or no key raises `CloudLockError`. `fake` and `ollama` are
built by `build_provider`, as today.
"""

import logging
from dataclasses import dataclass
from typing import Literal

from innova_agent.config import Settings
from innova_agent.machine import AgentName, CloudLockError, cloud_clearance
from steps.shared.llm.haiku import HaikuProvider
from steps.shared.llm.provider import ChatProvider, FakeProvider, OllamaProvider, build_provider

log = logging.getLogger(__name__)

ProviderName = Literal["fake", "ollama", "haiku"]
AgentProvider = FakeProvider | OllamaProvider | HaikuProvider


@dataclass(frozen=True)
class _Local:
    """The `ProviderSettings` of `build_provider` with the agent's choice in `llm_provider`."""

    llm_provider: str
    ollama_url: str
    llm_model: str
    llm_timeout_s: float


def provider_choice(agent: AgentName, settings: Settings) -> ProviderName:
    """The agent's own setting, else `LLM_PROVIDER`."""
    own = {
        "intake": settings.agent_intake_provider,
        "analysis": settings.agent_analysis_provider,
        "email": settings.agent_email_provider,
    }[agent]
    return own or settings.llm_provider


def cloud_provider(agent: AgentName, settings: Settings, model: str | None = None) -> HaikuProvider:
    """The cloud provider of `agent` (`model`, else `HAIKU_MODEL` of the settings). Raises
    `CloudLockError` when the guard refuses."""
    clearance = cloud_clearance(agent, settings)
    return HaikuProvider(settings.anthropic_api_key, model or settings.haiku_model, clearance)


def provider_for(agent: AgentName, settings: Settings) -> AgentProvider:
    """The provider of `agent`. Raises `CloudLockError` when `haiku` is chosen but the guard
    refuses."""
    choice = provider_choice(agent, settings)
    if choice == "haiku":
        return cloud_provider(agent, settings)
    local = _Local(choice, settings.ollama_url, settings.llm_model, settings.llm_timeout_s)
    return build_provider(local)


def analysis_provider(settings: Settings) -> ChatProvider | None:
    """The chat provider of the assistant model loop, or None (the rules answer).

    Only `ASSISTANT_MODE=llm` has one. With `AGENT_ANALYSIS_PROVIDER` empty, as before: Ollama
    when `LLM_PROVIDER=ollama`, else the rules. With it set: `fake` = the rules, `ollama` /
    `haiku` = that provider; a cloud refusal is logged and the panel gets the rules answer (a
    misconfiguration must not break the panel, and nothing reaches the cloud)."""
    if settings.assistant_mode != "llm":
        return None
    if provider_choice("analysis", settings) == "fake":
        return None
    try:
        return provider_for("analysis", settings)
    except CloudLockError as exc:
        log.warning("analysis agent: cloud refused, rules answer", extra={"reason": str(exc)})
        return None
