"""The agents layer (`innova_agent/agents`): the provider factory and its guard, `AgentSpec`,
`BaseAgent` bookkeeping and the `AnalysisAgent` around `run_llm`, with scripted providers and a
stub Messages client only: no LLM, no network, no real key. Assertions on names, counts and
reasons; the audit payload carries no text."""

import json
import logging
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session

from innova_agent.agents import factory
from innova_agent.agents.analysis import AnalysisAgent, AnalysisInput, analysis_spec
from innova_agent.agents.base import AgentSpec, DbAgentAudit, MemoryAgentAudit
from innova_agent.agents.factory import analysis_provider, provider_choice, provider_for
from innova_agent.api.assistant import get_assistant_provider
from innova_agent.assistant.context import item_data
from innova_agent.assistant.llm_loop import READ_ONLY_TOOLS, LoopLimits, model_tools
from innova_agent.config import Settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedProvider
from innova_agent.machine import CloudLockError
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools.context import ToolContext
from steps.shared.data.contract_data import ContractData
from steps.shared.llm import haiku
from steps.shared.llm.haiku import HaikuProvider
from steps.shared.llm.provider import ChatReply, FakeProvider, OllamaProvider, ToolRequest

AS_OF = date(2025, 6, 16)
FAKE_KEY = "sk-test-not-a-real-key-789"
CONSENT = "NDA-test"
QUESTION = "Which customers are late? QUESTION-TEXT-FIFTY"


class StubMessages:
    def __init__(self, steps: list[Any]) -> None:
        self.steps = steps
        self.calls: list[dict[str, Any]] = []

    def create(self, **params: Any) -> Any:
        self.calls.append(params)
        return self.steps.pop(0)


class StubClient:
    def __init__(self, *steps: Any) -> None:
        self.messages = StubMessages(list(steps))


def _reply(*blocks: dict[str, Any], stop: str = "end_turn") -> SimpleNamespace:
    usage = SimpleNamespace(input_tokens=100, output_tokens=10)
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=usage)


@pytest.fixture
def stub_sdk(monkeypatch: pytest.MonkeyPatch) -> StubClient:
    """Every HaikuProvider the factory builds gets this stub instead of the SDK client."""
    client = StubClient()
    monkeypatch.setattr(haiku, "_sdk_client", lambda _key, _retries: client)
    return client


def _settings(**values: Any) -> Settings:
    return Settings.model_validate(values)


def _cloud(**values: Any) -> Settings:
    base = {
        "cloud_llm_consent": CONSENT,
        "cloud_llm_agents": "analysis,email",
        "anthropic_api_key": FAKE_KEY,
    }
    return _settings(**{**base, **values})


# ---------------------------------------------------------------- factory
@pytest.mark.parametrize(
    ("mode", "llm"),
    [("rules", "fake"), ("rules", "ollama"), ("llm", "fake"), ("llm", "ollama")],
)
def test_assistant_provider_is_unchanged_while_the_agent_settings_are_empty(
    mode: str, llm: str
) -> None:
    """The rule before the factory: only ASSISTANT_MODE=llm with LLM_PROVIDER=ollama."""
    settings = _settings(assistant_mode=mode, llm_provider=llm)
    provider = get_assistant_provider(settings)
    if mode == "llm" and llm == "ollama":
        assert isinstance(provider, OllamaProvider)
        assert (provider.base_url, provider.model, provider.timeout_s) == (
            settings.ollama_url.rstrip("/"),
            settings.llm_model,
            settings.llm_timeout_s,
        )
    else:
        assert provider is None


@pytest.mark.parametrize(
    ("mode", "own", "cloud", "expected"),
    [
        ("rules", "haiku", True, None),
        ("llm", "fake", True, None),
        ("llm", "ollama", False, OllamaProvider),
        ("llm", "haiku", True, HaikuProvider),
        ("llm", "haiku", False, None),  # refused by the guard -> rules
    ],
)  # fmt: skip
def test_analysis_provider_per_agent_setting(
    stub_sdk: StubClient, mode: str, own: str, cloud: bool, expected: type | None
) -> None:
    values = {"assistant_mode": mode, "agent_analysis_provider": own}
    settings = _cloud(**values) if cloud else _settings(**values)
    provider = analysis_provider(settings)
    if expected is None:
        assert provider is None
    else:
        assert isinstance(provider, expected)


def test_a_cloud_refusal_is_logged_without_values(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    settings = _settings(
        assistant_mode="llm", agent_analysis_provider="haiku", anthropic_api_key=FAKE_KEY
    )
    assert analysis_provider(settings) is None
    assert "cloud refused" in caplog.text
    assert FAKE_KEY not in caplog.text + "".join(str(vars(r)) for r in caplog.records)


@pytest.mark.parametrize(
    ("agent", "values", "expected"),
    [
        ("intake", {}, "fake"),
        ("intake", {"llm_provider": "ollama"}, "ollama"),
        ("email", {"llm_provider": "ollama", "agent_email_provider": "fake"}, "fake"),
        ("analysis", {"agent_analysis_provider": "haiku"}, "haiku"),
    ],
)
def test_provider_choice(agent: Any, values: dict[str, Any], expected: str) -> None:
    assert provider_choice(agent, _settings(**values)) == expected


def test_provider_for_builds_each_kind(stub_sdk: StubClient) -> None:
    assert isinstance(provider_for("intake", _settings()), FakeProvider)
    assert isinstance(provider_for("intake", _settings(llm_provider="ollama")), OllamaProvider)
    cloud = provider_for("email", _cloud(agent_email_provider="haiku"))
    assert isinstance(cloud, HaikuProvider)
    assert cloud.model == "claude-haiku-5-5" and cloud.clearance.agent == "email"
    assert cloud._client is stub_sdk


@pytest.mark.parametrize(
    "values",
    [
        {"agent_intake_provider": "haiku"},  # consent does not cover intake
        {"agent_email_provider": "haiku", "cloud_llm_consent": ""},
        {"agent_email_provider": "haiku", "anthropic_api_key": ""},
    ],
)
def test_provider_for_refuses_without_the_guard(stub_sdk: StubClient, values: Any) -> None:
    agent = "intake" if "agent_intake_provider" in values else "email"
    with pytest.raises(CloudLockError):
        provider_for(agent, _cloud(**values))


def test_factory_module_exposes_the_provider_union() -> None:
    assert set(factory.AgentProvider.__args__) == {FakeProvider, OllamaProvider, HaikuProvider}


# ---------------------------------------------------------------- spec and tools
def test_spec_refuses_unknown_tools() -> None:
    with pytest.raises(ValueError, match="unknown tools"):
        AgentSpec(name="analysis", tools=("impact", "send_email"))


def test_model_tools_takes_the_agents_names() -> None:
    assert [t["function"]["name"] for t in model_tools()] == list(READ_ONLY_TOOLS)
    assert [t["function"]["name"] for t in model_tools(("impact",))] == ["impact"]
    with pytest.raises(ValueError, match="draft_supplier_email"):
        model_tools(("impact", "draft_supplier_email"))


def test_analysis_spec() -> None:
    spec = analysis_spec(LoopLimits(10.0, 3))
    assert spec.name == "analysis" and spec.tools == READ_ONLY_TOOLS
    assert spec.limits == LoopLimits(10.0, 3) and not spec.sends_email_text
    agent = AnalysisAgent(ScriptedProvider([]))
    assert [t["function"]["name"] for t in agent.tool_schemas()] == list(READ_ONLY_TOOLS)


# ---------------------------------------------------------------- analysis agent on fixtures
@pytest.fixture(scope="module")
def data(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ContractData]:
    out: Path = tmp_path_factory.mktemp("agents-contract")
    write_contract(ChainConfig(), out)
    with ContractData(out) as d:
        yield d


@pytest.fixture(scope="module")
def high(data: ContractData) -> DayItem:
    run = run_daily_triage(data, AS_OF)
    return next(i for i in run.items if i.source == "announced" and i.urgency == "High")


def _input(data: ContractData, item: DayItem) -> AnalysisInput:
    ctx = ToolContext(data=item_data(data, AS_OF, item, PipelineOptions()))
    return AnalysisInput(ctx=ctx, item=item, question=QUESTION, as_of=AS_OF)


def _no_text(details: dict[str, Any], *texts: str) -> None:
    dumped = json.dumps(details, default=str)
    for text in texts:
        assert text not in dumped


def test_analysis_agent_happy_path_and_audit(data: ContractData, high: DayItem) -> None:
    reply = "The tools answered. REPLY-TEXT-SEVEN"
    provider = ScriptedProvider(
        [ChatReply(tool_calls=(ToolRequest("impact", {"event_id": high.event_id}),)),
         ChatReply(content=reply)]
    )  # fmt: skip
    audit = MemoryAgentAudit()
    result = AnalysisAgent(provider, audit=audit).run(_input(data, high))
    assert result.output.source == "llm" and result.output.text == reply
    assert (result.agent, result.source, result.fallback_reason) == ("analysis", "llm", None)
    assert (result.provider, result.model, result.cloud, result.consent) == (
        "ScriptedProvider",
        "scripted",
        False,
        None,
    )
    assert result.tools_called == ("impact",)
    assert (result.calls, result.input_tokens, result.output_tokens) == (0, 0, 0)
    assert result.duration_ms >= 0
    [(entity, details)] = audit.rows
    assert entity == high.key and details["tools_called"] == ["impact"]
    assert set(details) == {
        "agent", "provider", "model", "cloud", "consent", "source", "fallback_reason",
        "tools_called", "calls", "input_tokens", "output_tokens", "duration_ms",
    }  # fmt: skip
    _no_text(details, reply, QUESTION)


def test_analysis_agent_keeps_the_loops_fallback(data: ContractData, high: DayItem) -> None:
    provider = ScriptedProvider([RuntimeError("boom")])
    result = AnalysisAgent(provider).run(_input(data, high))
    assert result.source == "rules" and result.fallback_reason == "provider_error"
    assert result.output.model == "scripted"


def test_an_error_outside_the_loop_falls_back_to_the_rules(
    data: ContractData, high: DayItem, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: Any, **_k: Any) -> Any:
        raise KeyError("tool bug")

    monkeypatch.setattr("innova_agent.agents.analysis.run_llm", broken)
    audit = MemoryAgentAudit()
    result = AnalysisAgent(ScriptedProvider([]), audit=audit).run(_input(data, high))
    assert result.source == "rules" and result.fallback_reason == "agent_error"
    assert result.output.fallback_reason == "agent_error"
    assert audit.rows[0][1]["fallback_reason"] == "agent_error"


def test_analysis_agent_on_haiku_with_a_stub_client(
    data: ContractData, high: DayItem, stub_sdk: StubClient
) -> None:
    """The real loop with the cloud provider: the tool result goes back under the tool_use id,
    counts reach the result, the consent reference reaches the audit row, no text does."""
    stub_sdk.messages.steps += [
        _reply(
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "tool_use", "id": "toolu_1", "name": "impact",
             "input": {"event_id": high.event_id}},
            stop="tool_use",
        ),
        _reply({"type": "text", "text": "The tools answered."}),
    ]  # fmt: skip
    provider = analysis_provider(_cloud(assistant_mode="llm", agent_analysis_provider="haiku"))
    assert isinstance(provider, HaikuProvider)
    audit = MemoryAgentAudit()
    result = AnalysisAgent(provider, audit=audit).run(_input(data, high))
    assert result.source == "llm" and result.tools_called == ("impact",)
    assert (result.cloud, result.consent, result.model) == (True, CONSENT, "claude-haiku-5-5")
    assert (result.calls, result.input_tokens, result.output_tokens) == (2, 200, 20)
    second = stub_sdk.messages.calls[1]["messages"]
    assert second[1]["content"][0]["type"] == "thinking"
    assert second[2]["content"][0]["tool_use_id"] == "toolu_1"
    assert "temperature" not in stub_sdk.messages.calls[0]
    _no_text(audit.rows[0][1], QUESTION, "The tools answered.", FAKE_KEY)


def test_db_audit_writes_one_agent_run_row(data: ContractData, high: DayItem) -> None:
    class FakeSession:
        def __init__(self) -> None:
            self.added: list[Any] = []

        def add(self, row: Any) -> None:
            self.added.append(row)

        def flush(self) -> None:
            return None

    session = FakeSession()
    audit = DbAgentAudit(cast(Session, session), actor="planner@test")
    AnalysisAgent(ScriptedProvider([]), audit=audit).run(_input(data, high))
    [row] = session.added
    assert (row.action, row.entity_type, row.entity_id) == ("agent_run", "event", high.key)
    assert row.details["source"] == "rules" and row.details["fallback_reason"] == "empty_answer"
    _no_text(row.details, QUESTION)


def test_haiku_needs_its_clearance_even_from_the_agent() -> None:
    with pytest.raises(CloudLockError):
        HaikuProvider(SecretStr(FAKE_KEY), "claude-haiku-5-5", None, client=StubClient())  # type: ignore[arg-type]
