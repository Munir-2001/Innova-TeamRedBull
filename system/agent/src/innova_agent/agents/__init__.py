"""The LLM agents (plan-haiku-agents §3): a thin layer over the existing LLM code. Deterministic
code still links, computes impact, picks the proposal and the priority; no agent sends anything.
`factory.provider_for` chooses each agent's provider and is the only place the cloud provider is
built (through the guard in `innova_agent.machine`)."""

from innova_agent.agents import analysis, base, factory

__all__ = ["analysis", "base", "factory"]
