"""Assistant model loop (#12, docs/reference/agent-plan.md §4 flow 3) with the scripted provider
only: no LLM and no network. The happy path, every fallback rule, the Ollama chat payload (httpx
replaced), the endpoint in llm mode (dependency override) and the eval runner. Assertions on kinds,
tool names, counts and reasons only (no names)."""

import json
from collections.abc import Iterator, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.assistant import get_assistant_provider
from innova_agent.api.main import create_app
from innova_agent.assistant import evals
from innova_agent.assistant.context import item_data
from innova_agent.assistant.llm_loop import (
    FORBIDDEN_TOOLS,
    READ_ONLY_TOOLS,
    LoopLimits,
    model_tools,
    run_llm,
)
from innova_agent.cli import main as cli_main
from innova_agent.config import Settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedProvider, Step
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools.context import ToolContext
from steps.shared.data.contract_data import ContractData
from steps.shared.llm.provider import (
    ChatReply,
    FakeProvider,
    Message,
    OllamaProvider,
    ToolRequest,
)
from tests.conftest import TEST_TOKEN

ANCHOR = "2025-06-16"
AS_OF = date.fromisoformat(ANCHOR)
HEADERS = {"X-Internal-Token": TEST_TOKEN}
CASES_FILE = Path(__file__).resolve().parents[2] / "evals" / "assistant_tools.jsonl"


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("assistant-llm-contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as d:
        yield d


@pytest.fixture(scope="module")
def anchor_run(data: ContractData) -> DailyRun:
    return run_daily_triage(data, AS_OF)


@pytest.fixture(scope="module")
def high(anchor_run: DailyRun) -> DayItem:
    return next(i for i in anchor_run.items if i.source == "announced" and i.urgency == "High")


def _ctx(data: ContractData, item: DayItem) -> ToolContext:
    return ToolContext(data=item_data(data, AS_OF, item, PipelineOptions()))


def _call(name: str, args: dict[str, Any] | None) -> ChatReply:
    return ChatReply(tool_calls=(ToolRequest(name, args),))


def _impact(item: DayItem) -> ChatReply:
    return _call("impact", {"event_id": item.event_id})


def _echo(messages: list[Message]) -> ChatReply:
    return evals.echo_answer(messages, "en")


def _ask(
    data: ContractData,
    item: DayItem,
    steps: Sequence[Step],
    question: str = "Which customers are late?",
    **kw: Any,
) -> tuple[Any, ToolContext, ScriptedProvider]:
    ctx = _ctx(data, item)
    provider = ScriptedProvider(steps)
    return run_llm(ctx, item, question, provider, as_of=AS_OF, **kw), ctx, provider


# ---------------------------------------------------------------- happy path
def test_happy_path_answers_from_the_tools(data: ContractData, high: DayItem) -> None:
    out, ctx, provider = _ask(data, high, [_impact(high), _call("propose_action", {}), _echo])
    assert out.source == "llm" and out.model == "scripted" and out.fallback_reason is None
    assert out.numbers_ok and out.kind == "customers" and out.language == "en"
    assert [c.name for c in out.tools_called] == ["impact", "propose_action"]
    assert [t.tool for t in ctx.traces] == ["impact", "propose_action"]
    assert out.tools_called[1].input["impact"] == "output of impact (this answer)"
    assert f"customer_lines_hit {high.impact.summary.customer_lines_hit}" in out.text
    assert out.facts == {} and out.key == high.key and out.as_of == AS_OF
    # the model saw only the read-only tools, and JSON tool messages
    assert [t["function"]["name"] for t in provider.tools] == list(READ_ONLY_TOOLS)
    last = provider.seen[-1]
    assert last[0]["role"] == "system" and ANCHOR in last[0]["content"]
    assert last[1] == {"role": "user", "content": "Which customers are late?"}
    tool_msgs = [m for m in last if m["role"] == "tool"]
    assert [m["tool_name"] for m in tool_msgs] == ["impact", "propose_action"]
    assert json.loads(tool_msgs[0]["content"])["event_id"] == high.event_id


def test_propose_on_the_day_impact_and_what_if_is_estimated(
    data: ContractData, high: DayItem
) -> None:
    out, _, _ = _ask(data, high, [_call("propose_action", {"impact": "day"}), _echo], "why?")
    assert out.source == "llm" and out.tools_called[0].input["impact"].endswith("(day's run)")
    assert out.estimated is False
    original = high.arrival.d_original
    assert original is not None
    arrivals = [{"on": original.isoformat(), "qty": 1.0}]
    what = _call("impact", {"event_id": high.event_id, "arrivals": arrivals})
    out, _, _ = _ask(data, high, [what, _echo], "what if?")
    assert out.source == "llm" and out.estimated is True


def test_a_tool_refusal_goes_back_to_the_model(data: ContractData, high: DayItem) -> None:
    unknown_supplier = _call("supplier_history", {"supplier": "00000000", "as_of": ANCHOR})
    reply = ChatReply(content="The tools could not answer.")
    out, _, provider = _ask(data, high, [unknown_supplier, reply])
    assert out.source == "llm" and out.text == "The tools could not answer."
    assert [m["role"] for m in provider.seen[-1]][-2:] == ["assistant", "tool"]


def test_the_model_tools_hide_the_writing_tools() -> None:
    names = {t["function"]["name"] for t in model_tools()}
    assert names == set(READ_ONLY_TOOLS) and not names & FORBIDDEN_TOOLS
    propose = next(t for t in model_tools() if t["function"]["name"] == "propose_action")
    assert set(propose["function"]["parameters"]["properties"]) == {"impact"}


# ---------------------------------------------------------------- fallbacks
def _bad(item: DayItem) -> dict[str, list[Step]]:
    eid = item.event_id
    return {
        "hallucinated number": [_impact(item), ChatReply(content="Customer lines late: 987.")],
        "forbidden draft": [_call("draft_supplier_email", {})],
        "forbidden log": [_call("log_decision", {"event_id": eid})],
        "unknown tool": [_call("send_email", {})],
        "args not an object": [_call("impact", None)],
        "args do not validate": [_call("impact", {"event_id": "x"})],
        "another event": [_call("impact", {"event_id": eid + 1})],
        "after as_of": [_call("supplier_history", {"supplier": "1", "as_of": "2025-06-17"})],
        "another email": [_call("read_email", {"email_id": "nope"})],
        "propose bad impact": [_call("propose_action", {"impact": "tomorrow"})],
        "propose extra key": [_call("propose_action", {"impact": "day", "x": 1})],
        "provider raises": [RuntimeError("boom")],
        "provider http timeout": [httpx.ReadTimeout("slow")],
        "empty answer": [ChatReply(content="   ")],
    }


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("hallucinated number", "numbers_check"),
        ("forbidden draft", "forbidden_tool"),
        ("forbidden log", "forbidden_tool"),
        ("unknown tool", "unknown_tool"),
        ("args not an object", "bad_args"),
        ("args do not validate", "bad_args"),
        ("another event", "bad_args"),
        ("after as_of", "bad_args"),
        ("another email", "bad_args"),
        ("propose bad impact", "bad_args"),
        ("propose extra key", "bad_args"),
        ("provider raises", "provider_error"),
        ("provider http timeout", "timeout"),
        ("empty answer", "empty_answer"),
    ],
)
def test_fallback_to_the_rules(data: ContractData, high: DayItem, case: str, reason: str) -> None:
    out, ctx, _ = _ask(data, high, _bad(high)[case])
    assert out.source == "rules" and out.fallback_reason == reason and out.model == "scripted"
    assert out.numbers_ok and out.kind == "customers"
    assert [c.name for c in out.tools_called] == ["impact"]  # the rules' own call
    assert not {t.tool for t in ctx.traces} & FORBIDDEN_TOOLS


def test_seven_tool_calls_stop_after_six(data: ContractData, high: DayItem) -> None:
    out, ctx, _ = _ask(data, high, [_impact(high)] * 7 + [_echo])
    assert out.fallback_reason == "too_many_tools" and out.source == "rules"
    assert [t.tool for t in ctx.traces] == ["impact"] * 6 + ["impact"]  # 6 loop + 1 rules
    many = ChatReply(tool_calls=(ToolRequest("impact", {"event_id": high.event_id}),) * 7)
    out, ctx, _ = _ask(data, high, [many])
    assert out.fallback_reason == "too_many_tools" and len(ctx.traces) == 7
    out, _, _ = _ask(data, high, [_impact(high)] * 6 + [_echo])
    assert out.source == "llm" and len(out.tools_called) == 6


def _clock(*ticks: float) -> Any:
    it = iter(ticks)
    return lambda: next(it)


@pytest.mark.parametrize(
    ("ticks", "traces"),
    [
        # the first reply comes back after the budget: its tool call never runs
        ((0.0, 0.0, 31.0), 1),
        # the budget is spent before the second model turn: one loop call, then the rules
        ((0.0, 0.0, 5.0, 30.0), 2),
    ],
)
def test_timeout_falls_back(
    data: ContractData, high: DayItem, ticks: tuple[float, ...], traces: int
) -> None:
    script: list[Step] = [_impact(high), _echo]
    out, ctx, provider = _ask(data, high, script, clock=_clock(*ticks), limits=LoopLimits(30, 6))
    assert out.fallback_reason == "timeout" and out.source == "rules"
    assert len(provider.seen) == 1 and len(ctx.traces) == traces


def test_the_fake_provider_never_answers(data: ContractData, high: DayItem) -> None:
    reply = FakeProvider().chat([], [], 1.0)
    assert reply == ChatReply()
    out = run_llm(_ctx(data, high), high, "why?", FakeProvider(), as_of=AS_OF)
    assert out.fallback_reason == "empty_answer" and out.model == "fake" and out.kind == "why"


def test_the_guard_is_held_per_tool_call(data: ContractData, high: DayItem) -> None:
    entered: list[int] = []

    class Guard:
        def __enter__(self) -> None:
            entered.append(1)

        def __exit__(self, *exc: object) -> None:
            return None

    out, _, _ = _ask(data, high, [_impact(high), _impact(high), _echo], guard=Guard)
    assert out.source == "llm" and len(entered) == 2
    _ask(data, high, [ChatReply()], guard=Guard)
    assert len(entered) == 3  # the fallback answer


# ---------------------------------------------------------------- scripted provider
def test_scripted_provider_replays_then_goes_quiet() -> None:
    p = ScriptedProvider([ChatReply(content="a"), ValueError("x")])
    assert p.chat([{"role": "user", "content": "q"}], [], 1).content == "a"
    with pytest.raises(ValueError, match="x"):
        p.chat([], [], 1)
    assert p.chat([], [], 1) == ChatReply() and len(p.seen) == 3


# ---------------------------------------------------------------- Ollama chat payload
def _ollama_post(
    monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any], status: int = 200
) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def fake_post(url: str, json: dict[str, Any], timeout: float) -> httpx.Response:
        seen.update(url=url, json=json, timeout=timeout)
        return httpx.Response(status, json=reply, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    return seen


def test_ollama_chat_payload_and_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    reply = {
        "message": {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "impact", "arguments": {"event_id": 22}}},
                {"function": {"name": "impact", "arguments": '{"event_id": 23}'}},
                {"function": {"name": "impact", "arguments": "{not json"}},
                {"function": {"name": "impact", "arguments": "[1]"}},
                {"function": {"name": "impact", "arguments": ""}},
                "garbage",
            ],
        }
    }
    seen = _ollama_post(monkeypatch, reply)
    tools = model_tools()
    messages: list[Message] = [{"role": "user", "content": "why?"}]
    out = OllamaProvider("http://ollama:11434/", "qwen2.5:14b", 60).chat(messages, tools, 12.5)
    assert seen["url"] == "http://ollama:11434/api/chat" and seen["timeout"] == 12.5
    body = seen["json"]
    assert body["model"] == "qwen2.5:14b" and body["stream"] is False
    assert body["messages"] == messages and body["options"] == {"temperature": 0}
    assert body["tools"][0]["type"] == "function"
    assert {"name", "description", "parameters"} <= set(body["tools"][0]["function"])
    assert [c.arguments for c in out.tool_calls] == [
        {"event_id": 22},
        {"event_id": 23},
        None,
        None,
        {},
        {},
    ]
    assert out.tool_calls[-1].name == ""


def test_ollama_chat_final_text_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _ollama_post(monkeypatch, {"message": {"content": "  ok  "}})
    assert OllamaProvider("http://x", "m", 1).chat([], [], 1) == ChatReply(content="ok")
    _ollama_post(monkeypatch, {})
    assert OllamaProvider("http://x", "m", 1).chat([], [], 1) == ChatReply()
    _ollama_post(monkeypatch, {"error": "x"}, status=500)
    with pytest.raises(httpx.HTTPStatusError):
        OllamaProvider("http://x", "m", 1).chat([], [], 1)


# ---------------------------------------------------------------- endpoint
@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _post(client: TestClient, key: str, body: dict[str, Any]) -> Any:
    return client.post(
        f"/ui/events/{key}/assistant", headers=HEADERS, params={"as_of": ANCHOR}, json=body
    )


def test_endpoint_in_llm_mode_uses_the_injected_provider(client: TestClient, high: DayItem) -> None:
    script = ScriptedProvider([_impact(high), _echo])
    client.app.dependency_overrides[get_assistant_provider] = lambda: script  # type: ignore[attr-defined]
    body = _post(client, high.key, {"question": "Which customers are late?"}).json()
    assert body["source"] == "llm" and body["model"] == "scripted" and body["numbers_ok"]
    assert body["fallback_reason"] is None and body["tools_called"][0]["name"] == "impact"
    # an explicit what-if form always takes the rules
    original = high.arrival.d_original
    assert original is not None
    what = _post(client, high.key, {"question": "what if", "what_if": {"date": str(original)}})
    assert what.json()["source"] == "rules" and what.json()["fallback_reason"] is None
    # a failing model falls back
    client.app.dependency_overrides[get_assistant_provider] = lambda: ScriptedProvider(  # type: ignore[attr-defined]
        [_call("log_decision", {})]
    )
    fb = _post(client, high.key, {"question": "why"}).json()
    assert fb["source"] == "rules" and fb["fallback_reason"] == "forbidden_tool"


def test_endpoint_default_is_rules(client: TestClient, high: DayItem) -> None:
    body = _post(client, high.key, {"question": "why"}).json()
    assert body["source"] == "rules" and body["model"] is None and body["fallback_reason"] is None


@pytest.mark.parametrize(
    ("mode", "llm", "is_ollama"),
    [("rules", "fake", False), ("rules", "ollama", False), ("llm", "fake", False),
     ("llm", "ollama", True)],
)  # fmt: skip
def test_the_model_loop_needs_llm_mode_and_ollama(mode: str, llm: str, is_ollama: bool) -> None:
    settings = Settings.model_validate({"assistant_mode": mode, "llm_provider": llm})
    provider = get_assistant_provider(settings)
    assert isinstance(provider, OllamaProvider) is is_ollama
    assert (provider is None) is not is_ollama


def test_settings_defaults() -> None:
    s = Settings()
    assert (s.assistant_mode, s.assistant_llm_timeout_s, s.assistant_llm_max_tools) == (
        "rules",
        30.0,
        6,
    )
    assert LoopLimits.from_settings(s) == LoopLimits(30.0, 6)


# ---------------------------------------------------------------- eval runner
def test_eval_cases_file_is_well_formed() -> None:
    cases = evals.load_cases(CASES_FILE)
    assert len(cases) >= 10 and len({c.id for c in cases}) == len(cases)
    assert {c.expected_kind for c in cases} == {"why", "what_if", "customers"}
    assert {c.language for c in cases} == {"it", "en"}
    assert all("run on silver when GPU free" in c.note for c in cases)
    assert all(set(c.expected_tools) <= set(READ_ONLY_TOOLS) for c in cases)


def test_eval_runner_on_the_scripted_provider(data: ContractData) -> None:
    cases = evals.load_cases(CASES_FILE)
    missing = cases[0].model_copy(update={"id": "missing", "key": "announced-999999"})
    results = evals.run_eval(
        data, [*cases, missing], evals.scripted_provider, LoopLimits(), PipelineOptions()
    )
    ok = results[:-1]
    assert all(r.tools_ok and r.numbers_ok and r.kind_ok and r.language_ok for r in ok)
    assert all(r.fallback_reason is None and r.source == "llm" for r in ok)
    assert results[-1].fallback_reason == "unknown_key" and not results[-1].tools_ok
    text = evals.report(results, "scripted")
    n = len(results)
    assert f"tools match {n - 1}/{n}" in text and f"fallbacks 1/{n}" in text


def test_echo_answer_reads_nested_fields() -> None:
    assert evals._get({"a": [{"b": 1}]}, "a.0.b") == 1
    assert evals._get({"a": []}, "a.0.b") is None
    assert evals._get({"a": 1}, "a.b") is None
    assert evals._word(True) == "yes" and evals._word({}) is None and evals._word(2.0) == "2"
    msg: list[Message] = [{"role": "tool", "tool_name": "x", "content": "{}"}]
    assert evals.echo_answer(msg, "it").content == "Dagli strumenti:\n- x: no answer"


def test_cli_eval_assistant(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    args = ["eval-assistant", "--data-dir", str(package_dir), "--cases", str(CASES_FILE)]
    assert cli_main(args) == 0
    out = capsys.readouterr().out
    assert "provider scripted:" in out and "fallbacks 0/" in out
    assert cli_main([*args, "--provider", "ollama"]) == 2
    assert "refused" in capsys.readouterr().err
    missing = [
        "eval-assistant",
        "--data-dir",
        str(package_dir / "nope"),
        "--cases",
        str(CASES_FILE),
    ]
    assert cli_main(missing) == 1


def test_cli_eval_assistant_ollama_uses_the_settings(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With LLM_PROVIDER=ollama the runner builds the Ollama provider; here nothing listens
    (conftest), so every case falls back: still no network beyond the dead local port."""
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("ASSISTANT_LLM_TIMEOUT_S", "1")

    def refuse(*_a: Any, **_k: Any) -> httpx.Response:
        raise httpx.ConnectError("no network in tests")

    monkeypatch.setattr(httpx, "post", refuse)
    args = ["eval-assistant", "--data-dir", str(package_dir), "--cases", str(CASES_FILE)]
    assert cli_main([*args, "--provider", "ollama"]) == 0
    out = capsys.readouterr().out
    assert "provider ollama:" in out and "provider_error" in out
