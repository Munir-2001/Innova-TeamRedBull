"""The cloud guard (`machine.cloud_clearance`) and the cloud settings: consent reference, the
agents it covers and an API key must all be set, on every machine and on the fixtures too. No
network, no real key: the key values here are made-up strings."""

from typing import Any

import pytest
from pydantic import ValidationError

from innova_agent.config import Settings
from innova_agent.machine import (
    AGENTS,
    CloudClearance,
    CloudLockError,
    cloud_clearance,
    consented_agents,
)

FAKE_KEY = "sk-test-not-a-real-key-123"
CONSENT = "NDA-2026-11-16"
SWITCH_LIKE = [
    "false", "False", " FALSE ", "0", "1", "no", "off", "true", "yes", "on", "none", "null",
    "x", "abc",
]  # fmt: skip
NOT_A_REFERENCE = (
    "cloud LLM refused for agent analysis: CLOUD_LLM_CONSENT must be the reference of the "
    "written permission, not a switch (boolean-like words and anything under 6 characters "
    "are refused)"
)


def _settings(**values: Any) -> Settings:
    """Settings from these values only (`model_validate` reads no env and no .env)."""
    return Settings.model_validate(values)


@pytest.mark.parametrize(
    ("machine", "consent", "agents", "key", "agent", "refused_by"),
    [
        ("laptop", "", "analysis", FAKE_KEY, "analysis", "CLOUD_LLM_CONSENT"),
        ("silver", "", "analysis", FAKE_KEY, "analysis", "CLOUD_LLM_CONSENT"),
        ("silver", "   ", "analysis", FAKE_KEY, "analysis", "CLOUD_LLM_CONSENT"),
        *[("silver", v, "analysis", FAKE_KEY, "analysis", NOT_A_REFERENCE) for v in SWITCH_LIKE],
        ("silver", CONSENT, "", FAKE_KEY, "analysis", "CLOUD_LLM_AGENTS"),
        ("silver", CONSENT, "email", FAKE_KEY, "analysis", "CLOUD_LLM_AGENTS"),
        ("silver", CONSENT, "analysis,email", FAKE_KEY, "intake", "CLOUD_LLM_AGENTS"),
        ("silver", CONSENT, "analysis", "", "analysis", "ANTHROPIC_API_KEY"),
        ("silver", CONSENT, "analysis", "  ", "analysis", "ANTHROPIC_API_KEY"),
        ("silver", CONSENT, "analysis", FAKE_KEY, "planner", "unknown agent"),
        ("laptop", CONSENT, "analysis", FAKE_KEY, "analysis", None),
        ("local", CONSENT, " Analysis , EMAIL ", FAKE_KEY, "email", None),
        ("silver", CONSENT, "intake,analysis,email", FAKE_KEY, "intake", None),
    ],
)  # fmt: skip
def test_guard_table(
    machine: str, consent: str, agents: str, key: str, agent: str, refused_by: str | None
) -> None:
    settings = _settings(
        machine=machine, cloud_llm_consent=consent, cloud_llm_agents=agents, anthropic_api_key=key
    )
    if refused_by is None:
        clearance = cloud_clearance(agent, settings)
        assert clearance.agent == agent and clearance.consent == CONSENT
        return
    with pytest.raises(CloudLockError) as err:
        cloud_clearance(agent, settings)
    message = str(err.value)
    assert refused_by in message
    assert FAKE_KEY not in message and CONSENT not in message
    if refused_by == NOT_A_REFERENCE:
        # Short values ("no", "on", "x") occur inside the wording, so the proof that the value
        # is not echoed is the whole message: it is the same fixed text for every value.
        assert message == NOT_A_REFERENCE
        assert repr(consent.strip()) not in message and f'"{consent.strip()}"' not in message


def test_defaults_refuse_every_agent() -> None:
    settings = _settings()
    for agent in AGENTS:
        with pytest.raises(CloudLockError):
            cloud_clearance(agent, settings)


def test_a_clearance_cannot_be_made_by_hand() -> None:
    with pytest.raises(CloudLockError):
        CloudClearance("analysis", CONSENT)
    with pytest.raises(CloudLockError):
        CloudClearance("analysis", CONSENT, _token=object())


def test_the_key_never_shows_in_the_settings_or_the_clearance() -> None:
    settings = _settings(
        cloud_llm_consent=CONSENT, cloud_llm_agents="analysis", anthropic_api_key=FAKE_KEY
    )
    assert FAKE_KEY not in repr(settings) and FAKE_KEY not in str(settings.model_dump())
    assert FAKE_KEY not in repr(cloud_clearance("analysis", settings))


def test_consented_agents_parses_the_list() -> None:
    assert consented_agents(_settings(cloud_llm_agents=" Intake,,email ")) == {"intake", "email"}
    assert consented_agents(_settings()) == frozenset()


# ---------------------------------------------------------------- settings
def test_cloud_settings_defaults() -> None:
    s = _settings()
    assert s.haiku_model == "claude-haiku-5-5"
    assert s.anthropic_api_key.get_secret_value() == ""
    assert (s.cloud_llm_consent, s.cloud_llm_agents) == ("", "")
    assert (s.agent_intake_provider, s.agent_analysis_provider, s.agent_email_provider) == (
        "",
        "",
        "",
    )


@pytest.mark.parametrize(
    ("raw", "expected"), [("fake", "fake"), (" Ollama ", "ollama"), ("", "fake")]
)
def test_llm_provider_names(raw: str, expected: str) -> None:
    assert _settings(llm_provider=raw).llm_provider == expected


@pytest.mark.parametrize("field", ["llm_provider", "agent_analysis_provider"])
def test_a_provider_typo_fails_loudly(field: str) -> None:
    with pytest.raises(ValidationError):
        _settings(**{field: "olama"})


def test_llm_provider_haiku_is_per_agent_only() -> None:
    """The cloud provider is chosen per agent; LLM_PROVIDER stays fake / ollama."""
    with pytest.raises(ValidationError):
        _settings(llm_provider="haiku")
    assert _settings(agent_email_provider="HAIKU").agent_email_provider == "haiku"


def test_env_typo_fails_at_start_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "ollamma")
    with pytest.raises(ValidationError):
        Settings()
