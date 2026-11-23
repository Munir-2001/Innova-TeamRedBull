"""`HaikuProvider`: the cloud provider (Anthropic Messages API, model `claude-haiku-5-5`).

It implements the three protocols of `provider.py` (`rephrase`, `chat`, `extract_json`), so it
drops into every call site of the fake and Ollama providers, and `PdfJsonExtractor`
(`extract_json_pdfs`, the order confirmations' PDF reader). It can only be built with the
`CloudClearance` of `innova_agent.machine.cloud_clearance` (consent reference, the agent covered,
an API key); `innova_agent/agents/factory.py` is the one place that does it.

The official `anthropic` SDK is an optional extra (`uv sync --extra cloud`) and is imported only
when a real client is built; tests inject a stub client and need neither the SDK nor a key.

Mapping of the repo's chat messages (Ollama / OpenAI shape, no tool-call ids) to the Messages API:

- `role: system` messages     -> the top-level `system` text
- an assistant message with `tool_calls` -> assistant content with `tool_use` blocks
- the `role: tool` messages after it     -> ONE user message of `tool_result` blocks, in order
- the reply's `tool_use` blocks          -> `ChatReply.tool_calls`; its text blocks -> `content`

The model thinks (adaptive thinking is on by default on Haiku 5.5), and its thinking blocks must
go back unchanged with the tool results. The repo's messages cannot carry them, so the provider
keeps the native content of each tool-call turn it returned and puts it back in place when it
rebuilds the history (one provider per conversation; a history with no assistant turn starts a
new one). No sampling parameters are sent: Haiku 5.5 refuses non-default values.

A `refusal` or `max_tokens` stop, an API error or a timeout raises `HaikuError` (`HaikuTimeout`
is also a `TimeoutError`); callers already turn a provider error into their fallback. Errors
carry the exception type and status code only. Nothing logs the key, the prompt or the reply:
the provider keeps counts (`usage`) and logs them at debug level.
"""

import base64
import copy
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from pydantic import SecretStr

from innova_agent.machine import CloudClearance, CloudLockError
from steps.shared.llm.provider import (
    ChatReply,
    Message,
    ProviderStatus,
    ToolRequest,
    rephrase_prompt,
)

log = logging.getLogger(__name__)

HAIKU_MODEL = "claude-haiku-5-5"
TOOL_NAME = "record_reading"  # the one tool `extract_json_pdfs` forces
Effort = Literal["low", "medium", "high"]
_GOOD_STOPS = frozenset({"end_turn", "tool_use", "stop_sequence"})


class HaikuError(RuntimeError):
    """A cloud call that gave no usable answer. `reason`: `refusal`, `max_tokens`,
    `stop:<reason>`, `timeout`, `mapping`, `no_tool_use` or `api:<ExceptionType>[:<status>]`."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"haiku provider: {reason}")
        self.reason = reason


class HaikuTimeout(HaikuError, TimeoutError):
    """The call ran out of its time budget (the assistant loop's `timeout` fallback)."""


class MessagesAPI(Protocol):
    def create(self, **params: Any) -> Any: ...


class MessagesClient(Protocol):
    """What the provider uses of `anthropic.Anthropic`: `client.messages.create(...)`."""

    @property
    def messages(self) -> MessagesAPI: ...


@dataclass
class ProviderUsage:
    """Counts only: calls attempted (one that failed or timed out too) and tokens billed, as
    the API reports them."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


def _sdk_client(api_key: SecretStr, max_retries: int) -> MessagesClient:
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError(
            "the cloud provider needs the optional 'cloud' extra: uv sync --extra cloud"
        ) from exc
    # the SDK's overloaded `create` is wider than the protocol's; only `create` is used
    return cast(
        MessagesClient,
        anthropic.Anthropic(api_key=api_key.get_secret_value(), max_retries=max_retries),
    )


def _is_timeout(exc: BaseException) -> bool:
    """The SDK's `APITimeoutError` (matched by name: the SDK may not be installed) or a plain
    `TimeoutError`."""
    return isinstance(exc, TimeoutError) or any(
        cls.__name__ == "APITimeoutError" for cls in type(exc).__mro__
    )


def _api_reason(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None)
    return f"api:{type(exc).__name__}" + (f":{status}" if isinstance(status, int) else "")


def anthropic_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """One tool of `provider.tool_schema` (function format) as a Messages API tool."""
    function = tool.get("function")
    if tool.get("type") != "function" or not isinstance(function, dict):
        raise HaikuError("mapping")
    return {
        "name": function["name"],
        "description": function.get("description", ""),
        "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
    }


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """A copy of `schema` where every object without `additionalProperties` gets `false`:
    structured outputs accept only closed objects."""
    out = copy.deepcopy(schema)

    def close(node: Any) -> None:
        if isinstance(node, dict):
            kind = node.get("type")
            is_object = kind == "object" or (isinstance(kind, list) and "object" in kind)
            if is_object and "properties" in node:
                node.setdefault("additionalProperties", False)
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)

    close(out)
    return out


def pdf_payload(
    system: str,
    user: str,
    pdfs: Sequence[tuple[str, bytes]],
    schema: dict[str, Any],
    max_tokens: int,
) -> dict[str, Any]:
    """The request of `extract_json_pdfs`: the PDFs as base64 `document` blocks, then the text,
    and one forced tool whose `input_schema` is `schema` (its input is the answer).

    No `output_config` and no closed-object rewrite of the schema: this is the body the real
    confirmation runs used, and with a forced tool Haiku 5.5 answers with the tool call."""
    content: list[dict[str, Any]] = [
        {
            "type": "document",
            "title": name,
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(data).decode("ascii"),
            },
        }
        for name, data in pdfs
    ]
    content.append({"type": "text", "text": user})
    return {
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": content}],
        "tools": [
            {
                "name": TOOL_NAME,
                "description": "Record the reading of the attached PDFs.",
                "input_schema": schema,
            }
        ],
        "tool_choice": {"type": "tool", "name": TOOL_NAME},
    }


def _block_dict(block: Any) -> dict[str, Any]:
    """A content block of a reply (an SDK object or, from a stub, a dict) as a plain dict."""
    if isinstance(block, dict):
        return block
    dump = getattr(block, "model_dump", None)
    if callable(dump):
        dumped = dump(exclude_none=True)
        if isinstance(dumped, dict):
            return dumped
    raise HaikuError("mapping")


def _tool_use_names(content: Sequence[dict[str, Any]]) -> list[str]:
    return [str(b.get("name")) for b in content if b.get("type") == "tool_use"]


class HaikuProvider:
    """The cloud provider. `client` is injectable (tests); without it the SDK client is built
    from `api_key`, which is not kept on the instance."""

    def __init__(
        self,
        api_key: SecretStr,
        model: str,
        clearance: CloudClearance,
        *,
        client: MessagesClient | None = None,
        effort: Effort = "low",
        chat_max_tokens: int = 4000,
        rephrase_max_tokens: int = 2000,
        extract_max_tokens: int = 8000,
        # Haiku 5.5 allows far more output; 16000 keeps a non-streaming call inside the HTTP
        # timeout and leaves room for a long confirmation (8192 cut one of ~42 lines, #62)
        pdf_max_tokens: int = 16000,
        max_retries: int = 1,
    ) -> None:
        if not isinstance(clearance, CloudClearance):
            raise CloudLockError("the cloud provider needs a clearance from cloud_clearance")
        self.model = model
        self.clearance = clearance
        self.effort: Effort = effort
        self.chat_max_tokens = chat_max_tokens
        self.rephrase_max_tokens = rephrase_max_tokens
        self.extract_max_tokens = extract_max_tokens
        self.pdf_max_tokens = pdf_max_tokens
        self.usage = ProviderUsage()
        # (input, output) tokens of the last `extract_json` or `extract_json_pdfs`, as
        # `OllamaProvider.last_tokens`
        self.last_tokens: tuple[int, int] | None = None
        self.call_tokens: tuple[int, int] | None = None  # the latest call's, set before its stop
        self._client = client if client is not None else _sdk_client(api_key, max_retries)
        # the native content (thinking + text + tool_use blocks, as returned) of each tool-call
        # turn, sent back unchanged
        self._turns: list[list[Any]] = []

    # ---- protocols ----------------------------------------------------------------------------
    def status(self) -> ProviderStatus:
        """No network call: the provider exists only with a key and a clearance. `probed` is
        false, so this answer is never taken as proof that the API is alive."""
        return ProviderStatus(True, self.model, True, "cloud provider (not probed)", probed=False)

    def rephrase(self, text: str, language: str) -> str:
        """One call, no tools. The caller checks the facts and falls back to the template."""
        response = self._call(
            "rephrase",
            None,
            max_tokens=self.rephrase_max_tokens,
            messages=[{"role": "user", "content": rephrase_prompt(text, language)}],
            output_config={"effort": self.effort},
        )
        return self._text(response)

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        """One call with structured output under `schema` (closed objects); the JSON text."""
        self.last_tokens = None
        response = self._call(
            "extract",
            timeout_s,
            max_tokens=self.extract_max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": strict_schema(schema)},
            },
        )
        usage = getattr(response, "usage", None)
        self.last_tokens = (
            int(getattr(usage, "input_tokens", 0) or 0),
            int(getattr(usage, "output_tokens", 0) or 0),
        )
        return self._text(response)

    def extract_json_pdfs(
        self,
        system: str,
        user: str,
        pdfs: Sequence[tuple[str, bytes]],
        schema: dict[str, Any],
        timeout_s: float,
    ) -> str:
        """One call on the PDFs (file name, bytes) with the forced tool of `pdf_payload`; the
        tool's input as JSON text. No such tool call in the answer raises `HaikuError`; the
        tokens of the call stay in `last_tokens` also then."""
        self.last_tokens = None
        try:
            response = self._call(
                "extract_pdf",
                timeout_s,
                **pdf_payload(system, user, pdfs, schema, self.pdf_max_tokens),
            )
        finally:
            # a cut-off or refused answer is billed too: its tokens stay readable (#62)
            self.last_tokens = self.call_tokens
        for block in getattr(response, "content", None) or ():
            found = _block_dict(block)
            if found.get("type") == "tool_use" and found.get("name") == TOOL_NAME:
                return json.dumps(found.get("input") or {})
        raise HaikuError("no_tool_use")

    def chat(
        self, messages: list[Message], tools: list[dict[str, Any]], timeout_s: float
    ) -> ChatReply:
        """One model turn with `tools`. Raises `HaikuError` (or `HaikuTimeout`) on failure."""
        if not any(m.get("role") == "assistant" for m in messages):
            self._turns = []  # a new conversation
        system, api_messages = self.to_api_messages(messages)
        params: dict[str, Any] = {
            "max_tokens": self.chat_max_tokens,
            "messages": api_messages,
            "output_config": {"effort": self.effort},
        }
        if system:
            params["system"] = system
        if tools:
            params["tools"] = [anthropic_tool(t) for t in tools]
        response = self._call("chat", timeout_s, **params)
        raw = list(getattr(response, "content", None) or ())
        content = [_block_dict(b) for b in raw]
        calls = tuple(
            ToolRequest(
                str(b.get("name", "")), b["input"] if isinstance(b.get("input"), dict) else None
            )
            for b in content
            if b.get("type") == "tool_use"
        )
        if calls:
            self._turns.append(raw)
        return ChatReply(content=self._text(response), tool_calls=calls)

    # ---- mapping ------------------------------------------------------------------------------
    def to_api_messages(self, messages: list[Message]) -> tuple[str, list[dict[str, Any]]]:
        """The repo's messages as (system text, Messages API messages); see the module doc."""
        system: list[str] = []
        out: list[dict[str, Any]] = []
        pending: list[str] = []  # tool_use ids of the last assistant turn, in order
        results: list[dict[str, Any]] = []
        turn = 0

        def flush() -> None:
            if not pending and not results:
                return
            if len(results) != len(pending):
                raise HaikuError("mapping")
            out.append({"role": "user", "content": list(results)})
            pending.clear()
            results.clear()

        for message in messages:
            role = message.get("role")
            if role == "tool":
                if len(results) >= len(pending):
                    raise HaikuError("mapping")
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": pending[len(results)],
                        "content": str(message.get("content", "")),
                    }
                )
                continue
            flush()
            text = str(message.get("content") or "")
            if role == "system":
                system.append(text)
            elif role == "user":
                out.append({"role": "user", "content": text})
            elif role == "assistant":
                calls = message.get("tool_calls") or []
                if not calls:
                    out.append({"role": "assistant", "content": text})
                    continue
                content = self._assistant_content(turn, text, calls)
                turn += 1
                blocks = [_block_dict(b) for b in content]
                pending.extend(str(b["id"]) for b in blocks if b.get("type") == "tool_use")
                out.append({"role": "assistant", "content": content})
            else:
                raise HaikuError("mapping")
        flush()
        return "\n\n".join(system), out

    def _assistant_content(
        self, turn: int, text: str, calls: Sequence[dict[str, Any]]
    ) -> list[Any]:
        """The native content of tool-call turn `turn` when it matches the calls (thinking
        blocks kept unchanged), else text + `tool_use` blocks with ids of our own."""
        names = [str((c.get("function") or {}).get("name", "")) for c in calls]
        if turn < len(self._turns):
            native = self._turns[turn]
            if _tool_use_names([_block_dict(b) for b in native]) == names:
                return native
        blocks: list[Any] = [{"type": "text", "text": text}] if text else []
        for i, call in enumerate(calls):
            function = call.get("function") or {}
            args = function.get("arguments")
            blocks.append(
                {
                    "type": "tool_use",
                    "id": f"toolu_repo_{turn}_{i}",
                    "name": str(function.get("name", "")),
                    "input": args if isinstance(args, dict) else {},
                }
            )
        return blocks

    # ---- one call -----------------------------------------------------------------------------
    def _call(self, kind: str, timeout_s: float | None, **params: Any) -> Any:
        self.call_tokens = None
        if timeout_s is not None:
            params["timeout"] = timeout_s
        self.usage.calls += 1  # every attempt: a call that fails may be billed all the same
        try:
            response = self._client.messages.create(model=self.model, **params)
        except Exception as exc:  # the SDK's typed errors; only the type leaves this method
            if _is_timeout(exc):
                raise HaikuTimeout("timeout") from None
            raise HaikuError(_api_reason(exc)) from None
        usage = getattr(response, "usage", None)
        tokens_in = int(getattr(usage, "input_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
        self.usage.input_tokens += tokens_in
        self.usage.output_tokens += tokens_out
        self.call_tokens = (tokens_in, tokens_out)  # kept also when the stop raises below
        stop = str(getattr(response, "stop_reason", "") or "")
        log.debug(
            "haiku call",
            extra={
                "kind": kind,
                "agent": self.clearance.agent,
                "stop": stop,
                "input_tokens": tokens_in,
                "output_tokens": tokens_out,
            },
        )
        if stop in ("refusal", "max_tokens"):
            raise HaikuError(stop)
        if stop not in _GOOD_STOPS:
            raise HaikuError(f"stop:{stop or 'none'}")
        return response

    @staticmethod
    def _text(response: Any) -> str:
        blocks = [_block_dict(b) for b in getattr(response, "content", None) or ()]
        return "\n".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text").strip()
