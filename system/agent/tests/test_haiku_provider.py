"""`HaikuProvider` with a stub client: no network, no SDK call, no real key. The message and tool
mapping, the thinking blocks sent back unchanged, the stop reasons and errors, the counts, and
the key / prompt / reply never in logs or errors."""

import copy
import logging
import traceback
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from innova_agent.config import Settings
from innova_agent.machine import CloudClearance, CloudLockError, cloud_clearance
from steps.shared.llm.haiku import (
    HAIKU_MODEL,
    HaikuError,
    HaikuProvider,
    HaikuTimeout,
    anthropic_tool,
    strict_schema,
)
from steps.shared.llm.provider import Message, rephrase_prompt, tool_schema

FAKE_KEY = "sk-test-not-a-real-key-456"
SECRET_PROMPT = "PROMPT-TEXT-7f3a"
SECRET_REPLY = "REPLY-TEXT-9c1e"


def _clearance(agent: str = "analysis") -> CloudClearance:
    settings = Settings.model_validate(
        {
            "cloud_llm_consent": "NDA-test",
            "cloud_llm_agents": "intake,analysis,email",
            "anthropic_api_key": FAKE_KEY,
        }
    )
    return cloud_clearance(agent, settings)


def _reply(
    *blocks: dict[str, Any], stop: str = "end_turn", tokens: tuple[int, int] = (10, 5)
) -> SimpleNamespace:
    usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1])
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=usage)


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _thinking(sig: str) -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": sig}


def _use(id_: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": id_, "name": name, "input": args}


class StubMessages:
    def __init__(self, steps: list[Any]) -> None:
        self.steps = steps
        self.calls: list[dict[str, Any]] = []

    def create(self, **params: Any) -> Any:
        self.calls.append(copy.deepcopy(params))
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class StubClient:
    def __init__(self, *steps: Any) -> None:
        self.messages = StubMessages(list(steps))


def _provider(*steps: Any, agent: str = "analysis") -> tuple[HaikuProvider, StubClient]:
    client = StubClient(*steps)
    provider = HaikuProvider(SecretStr(FAKE_KEY), HAIKU_MODEL, _clearance(agent), client=client)
    return provider, client


TOOLS = [
    tool_schema("impact", "Impact of the event", {"type": "object", "properties": {}}),
    tool_schema("find_po_line", "The PO line", {"type": "object", "properties": {}}),
]


# ---------------------------------------------------------------- construction
def test_status_is_not_a_probe() -> None:
    """`status()` makes no call, so it says so: it is no proof that the API is alive."""
    provider, client = _provider()
    state = provider.status()
    assert state.probed is False and state.reachable and state.model_available
    assert client.messages.calls == []


def test_needs_a_clearance() -> None:
    with pytest.raises(CloudLockError):
        HaikuProvider(SecretStr(FAKE_KEY), HAIKU_MODEL, object(), client=StubClient())  # type: ignore[arg-type]


def test_builds_the_sdk_client_without_a_call() -> None:
    """Without a stub the SDK client is built (no request is made); the key is not kept."""
    pytest.importorskip("anthropic")
    provider = HaikuProvider(SecretStr(FAKE_KEY), HAIKU_MODEL, _clearance())
    assert FAKE_KEY not in repr(provider) and FAKE_KEY not in repr(vars(provider))
    assert provider.status().model == HAIKU_MODEL


# ---------------------------------------------------------------- chat mapping
def test_chat_maps_system_tools_and_two_results_into_one_user_message() -> None:
    first = _reply(
        _thinking("sig-1"),
        _text("Looking."),
        _use("toolu_a", "impact", {"event_id": "e1"}),
        _use("toolu_b", "find_po_line", {"event_id": "e1"}),
        stop="tool_use",
    )
    second = _reply(_text("Two customers are late."))
    provider, client = _provider(first, second)
    messages: list[Message] = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "who is late?"},
    ]
    reply = provider.chat(messages, TOOLS, 12.5)
    assert [(c.name, c.arguments) for c in reply.tool_calls] == [
        ("impact", {"event_id": "e1"}),
        ("find_po_line", {"event_id": "e1"}),
    ]
    assert reply.content == "Looking."
    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["system"] == "rules"
    assert call["messages"] == [{"role": "user", "content": "who is late?"}]
    assert call["tools"][0] == {
        "name": "impact",
        "description": "Impact of the event",
        "input_schema": {"type": "object", "properties": {}},
    }
    assert call["timeout"] == 12.5 and call["output_config"] == {"effort": "low"}
    assert not {"temperature", "top_p", "top_k", "thinking", "tool_choice"} & set(call)

    # the assistant loop appends the turn and one tool message per call (llm_loop.run_tools)
    messages += [
        {
            "role": "assistant",
            "content": reply.content,
            "tool_calls": [
                {"function": {"name": c.name, "arguments": c.arguments}} for c in reply.tool_calls
            ],
        },
        {"role": "tool", "tool_name": "impact", "content": '{"x": 1}'},
        {"role": "tool", "tool_name": "find_po_line", "content": '{"y": 2}'},
    ]
    final = provider.chat(messages, TOOLS, 10.0)
    assert final.content == "Two customers are late." and final.tool_calls == ()
    sent = client.messages.calls[1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    # the native turn goes back unchanged, thinking block included
    assert sent[1]["content"] == first.content
    assert sent[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_a", "content": '{"x": 1}'},
        {"type": "tool_result", "tool_use_id": "toolu_b", "content": '{"y": 2}'},
    ]


def test_a_history_from_elsewhere_gets_ids_of_its_own() -> None:
    provider, client = _provider(_reply(_text("ok")))
    messages: list[Message] = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "impact", "arguments": {"event_id": "e1"}}}]},
        {"role": "tool", "tool_name": "impact", "content": "{}"},
    ]  # fmt: skip
    provider.chat(messages, TOOLS, 5.0)
    sent = client.messages.calls[0]["messages"]
    assert sent[1]["content"] == [
        {"type": "tool_use", "id": "toolu_repo_0_0", "name": "impact", "input": {"event_id": "e1"}}
    ]
    assert sent[2]["content"][0]["tool_use_id"] == "toolu_repo_0_0"


def test_a_new_conversation_forgets_the_old_turns() -> None:
    provider, client = _provider(
        _reply(_use("toolu_old", "impact", {}), stop="tool_use"), _reply(_text("ok"))
    )
    provider.chat([{"role": "user", "content": "q1"}], TOOLS, 5.0)
    provider.chat([{"role": "user", "content": "q2"}], TOOLS, 5.0)
    assert provider._turns == []


@pytest.mark.parametrize(
    "messages",
    [
        [{"role": "user", "content": "q"}, {"role": "tool", "content": "{}"}],
        [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "impact", "arguments": {}}},
                {"function": {"name": "impact", "arguments": {}}}]},
            {"role": "tool", "content": "{}"},
        ],
        [{"role": "robot", "content": "q"}],
    ],
)  # fmt: skip
def test_bad_histories_are_provider_errors(messages: list[Message]) -> None:
    provider, client = _provider(_reply(_text("never")))
    with pytest.raises(HaikuError) as err:
        provider.chat(messages, TOOLS, 5.0)
    assert err.value.reason == "mapping" and client.messages.calls == []


def test_tool_arguments_that_are_not_an_object() -> None:
    bad = {"type": "tool_use", "id": "t", "name": "impact", "input": "oops"}
    provider, _ = _provider(_reply(bad, stop="tool_use"))
    reply = provider.chat([{"role": "user", "content": "q"}], TOOLS, 5.0)
    assert reply.tool_calls[0].arguments is None  # the loop's `bad_args`


def test_tool_format_is_checked() -> None:
    assert anthropic_tool(tool_schema("a", "b", {}))["input_schema"] == {
        "type": "object",
        "properties": {},
    }
    with pytest.raises(HaikuError):
        anthropic_tool({"name": "flat"})


# ---------------------------------------------------------------- stop reasons and errors
@pytest.mark.parametrize(
    ("stop", "reason"),
    [("refusal", "refusal"), ("max_tokens", "max_tokens"), ("pause_turn", "stop:pause_turn")],
)
def test_bad_stops_raise(stop: str, reason: str) -> None:
    provider, _ = _provider(_reply(_text(SECRET_REPLY), stop=stop))
    with pytest.raises(HaikuError) as err:
        provider.chat([{"role": "user", "content": "q"}], TOOLS, 5.0)
    assert err.value.reason == reason and SECRET_REPLY not in str(err.value)
    assert provider.usage.calls == 1  # billed all the same


class APITimeoutError(Exception):
    """Named as the SDK's timeout error."""


class APIStatusError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


def test_timeout_is_a_timeout_error() -> None:
    provider, _ = _provider(APITimeoutError(f"timed out with {FAKE_KEY}"))
    with pytest.raises(TimeoutError) as err:
        provider.chat([{"role": "user", "content": "q"}], TOOLS, 5.0)
    assert isinstance(err.value, HaikuTimeout) and err.value.reason == "timeout"


def test_api_errors_keep_only_the_type_and_status() -> None:
    leak = f"bad request {FAKE_KEY} {SECRET_PROMPT}"
    provider, _ = _provider(APIStatusError(leak, 429))
    with pytest.raises(HaikuError) as err:
        provider.chat([{"role": "user", "content": SECRET_PROMPT}], TOOLS, 5.0)
    assert err.value.reason == "api:APIStatusError:429"
    shown = "".join(traceback.format_exception(err.value))
    assert FAKE_KEY not in shown and SECRET_PROMPT not in shown
    assert err.value.__cause__ is None and err.value.__suppress_context__


# ---------------------------------------------------------------- rephrase and extract
def test_rephrase_is_one_plain_call() -> None:
    provider, client = _provider(_reply(_thinking("s"), _text("  Reworded.  ")))
    assert provider.rephrase("Hello, PO 1", "it") == "Reworded."
    call = client.messages.calls[0]
    assert call["messages"] == [{"role": "user", "content": rephrase_prompt("Hello, PO 1", "it")}]
    assert "tools" not in call and "system" not in call and call["max_tokens"] == 2000


def test_extract_json_uses_structured_output() -> None:
    schema = {
        "type": "object",
        "properties": {
            "lines": {
                "type": "array",
                "items": {"type": "object", "properties": {"q": {"type": ["number", "null"]}}},
            },
            "open": {"type": "object", "properties": {}, "additionalProperties": True},
        },
        "required": ["lines"],
    }
    before = copy.deepcopy(schema)
    provider, client = _provider(_reply(_text('{"lines": []}'), tokens=(300, 40)), agent="intake")
    out = provider.extract_json("sys", "user text", schema, 20.0)
    assert out == '{"lines": []}' and provider.last_tokens == (300, 40)
    call = client.messages.calls[0]
    sent = call["output_config"]["format"]
    assert sent["type"] == "json_schema" and call["output_config"]["effort"] == "low"
    assert sent["schema"]["additionalProperties"] is False
    assert sent["schema"]["properties"]["lines"]["items"]["additionalProperties"] is False
    assert sent["schema"]["properties"]["open"]["additionalProperties"] is True
    assert schema == before  # the caller's schema is not changed
    assert call["system"] == "sys" and call["timeout"] == 20.0


def test_strict_schema_on_the_v3_schema() -> None:
    from steps.s02_delay_event.llm_v3 import SCHEMA

    closed = strict_schema(SCHEMA)
    assert closed["additionalProperties"] is False
    assert closed["properties"]["lines"]["items"]["additionalProperties"] is False


# ---------------------------------------------------------------- counts and logs
def test_usage_counts_and_no_text_or_key_in_logs(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Other tests configure the app's logging (handlers, propagation); listen on the provider's
    # own logger so the result does not depend on test order.
    haiku_log = logging.getLogger("steps.shared.llm.haiku")
    monkeypatch.setattr(haiku_log, "propagate", True)
    monkeypatch.setattr(haiku_log, "disabled", False)
    haiku_log.addHandler(caplog.handler)
    monkeypatch.setattr(haiku_log, "handlers", [*haiku_log.handlers])
    caplog.set_level(logging.DEBUG, logger="steps.shared.llm.haiku")
    provider, _ = _provider(
        _reply(_use("t1", "impact", {}), stop="tool_use", tokens=(100, 20)),
        _reply(_text(SECRET_REPLY), tokens=(150, 30)),
    )
    first = provider.chat([{"role": "user", "content": SECRET_PROMPT}], TOOLS, 5.0)
    messages: list[Message] = [
        {"role": "user", "content": SECRET_PROMPT},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "impact", "arguments": {}}}]},
        {"role": "tool", "tool_name": "impact", "content": "{}"},
    ]  # fmt: skip
    assert first.tool_calls
    provider.chat(messages, TOOLS, 5.0)
    assert (provider.usage.calls, provider.usage.input_tokens, provider.usage.output_tokens) == (
        2,
        250,
        50,
    )
    dumped = caplog.text + "".join(str(vars(r)) for r in caplog.records)
    assert caplog.records and "haiku call" in caplog.text
    for secret in (FAKE_KEY, SECRET_PROMPT, SECRET_REPLY):
        assert secret not in dumped
