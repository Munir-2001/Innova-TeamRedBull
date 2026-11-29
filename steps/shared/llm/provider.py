"""LLM provider interface. The LLM only extracts fields, rephrases drafts and, in the assistant
loop, picks read-only tools and words their answer; it never decides.

Three protocols: `LLMProvider` (status, rephrase), `ChatProvider` (`chat` with tools, for the
assistant loop) and `JsonExtractor` (`extract_json`: one reading constrained by a JSON schema, for
the nightly email extraction). `FakeProvider` and `OllamaProvider` implement all three;
`innova_agent/llm/scripted.py` holds the scripted providers of the tests and evals.

A fourth, for the order confirmations only: `PdfJsonExtractor` (`extract_json_pdfs`: one reading
of PDFs constrained by a JSON schema). `HaikuProvider` (`haiku.py`) is the only real one;
`FakePdfExtractor` answers without the network.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx


class ProviderSettings(Protocol):
    """The settings `build_provider` reads (the app's `Settings` carries them)."""

    @property
    def llm_provider(self) -> str: ...
    @property
    def ollama_url(self) -> str: ...
    @property
    def llm_model(self) -> str: ...
    @property
    def llm_timeout_s(self) -> float: ...


@dataclass(frozen=True)
class ProviderStatus:
    reachable: bool
    model: str
    model_available: bool
    detail: str = ""
    probed: bool = True
    """False when the status was answered without asking the server (the cloud provider): it is
    then no proof that the provider is alive."""


Message = dict[str, Any]
"""One chat message in the Ollama / OpenAI shape: `role`, `content`, and `tool_calls` (assistant)
or `tool_name` (tool)."""


@dataclass(frozen=True)
class ToolRequest:
    """One tool call asked by the model. `arguments` is None when the model sent arguments that are
    not a JSON object (the loop treats that as invalid arguments)."""

    name: str
    arguments: dict[str, Any] | None


@dataclass(frozen=True)
class ChatReply:
    """The model's turn: tool calls to run, or (no tool calls) the final text."""

    content: str = ""
    tool_calls: tuple[ToolRequest, ...] = ()


class ChatProvider(Protocol):
    model: str

    def chat(
        self, messages: list[Message], tools: list[dict[str, Any]], timeout_s: float
    ) -> ChatReply:
        """One model turn on `messages` with `tools` (function format), within `timeout_s`."""
        ...


class JsonExtractor(Protocol):
    model: str

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        """The model's raw JSON text for `user` under `system`, constrained to `schema`."""
        ...


class PdfJsonExtractor(Protocol):
    model: str

    def extract_json_pdfs(
        self,
        system: str,
        user: str,
        pdfs: Sequence[tuple[str, bytes]],
        schema: dict[str, Any],
        timeout_s: float,
    ) -> str:
        """The model's raw JSON text for `user` and the PDFs (file name, bytes) under `system`,
        constrained to `schema`."""
        ...


ExtractionFailure = Literal["max_tokens", "refusal", "no_tool_use"]


class PdfExtractionError(RuntimeError):
    """A PDF extractor answered, but not with a usable reading. `reason` says why (a cut-off
    answer, a refusal, no tool call), never with any text of the document or the answer."""

    def __init__(self, message: str, reason: ExtractionFailure = "no_tool_use") -> None:
        super().__init__(message)
        self.reason: ExtractionFailure = reason


# What `FakePdfExtractor` answers by default: a valid reading with no documents (nothing invented).
FAKE_PDF_READING: dict[str, Any] = {"documents": []}

# What `FakeProvider.extract_json` answers: a valid v3 reading with no facts (nothing invented).
FAKE_READING: dict[str, Any] = {
    "event_type": "other",
    "sender_role": "unknown",
    "affects_delivery": False,
    "reason_category": "none",
    "reason_summary": "fake provider: no reading",
    "order_numbers": [],
    "supplier_refs": [],
    "lines": [],
    "proposed_date": None,
    "confidence": "low",
}


class LLMProvider(Protocol):
    model: str

    def status(self) -> ProviderStatus: ...

    def rephrase(self, text: str, language: str) -> str:
        """Reword a draft politely; facts (codes, numbers, dates) must stay as they are."""
        ...


def rephrase_prompt(text: str, language: str) -> str:
    """The rewording instruction every provider sends with a draft."""
    target = "Italian" if language == "it" else "English"
    return (
        f"Rewrite this purchasing email in polite, concise {target}. Keep every order "
        "number, item code, quantity and date exactly as written. Do not add facts, "
        "promises or numbers. Never write that we accept a new or later date. Reply with "
        f"the email text only.\n\n{text}"
    )


# Ollama context window of the extraction call (tokens, prompt + answer), per prompt version:
# body only (v3) = silver's `ask()` value, the prompt (~12k chars, ~4k tokens) leaves ~2k to answer;
# with PDFs (v3pdf) up to 24,000 more chars of attachments need the larger window.
NUM_CTX_BODY, NUM_CTX_PDF = 6144, 16384
NUM_CTX = NUM_CTX_PDF


class FakeProvider:
    """Deterministic stand-in used in tests and whenever the GPU is not free (no network)."""

    model = "fake"

    def status(self) -> ProviderStatus:
        return ProviderStatus(True, self.model, True, "fake provider (no LLM calls)")

    def rephrase(self, text: str, language: str) -> str:
        greeting = (
            ("Buongiorno,", "Buongiorno a tutti,")
            if language == "it"
            else ("Hello,", "Good morning,")
        )
        return text.replace(*greeting, 1)

    def chat(
        self, messages: list[Message], tools: list[dict[str, Any]], timeout_s: float
    ) -> ChatReply:
        """Safe default: no tool call and no text, so the assistant loop falls back to the rules."""
        return ChatReply()

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        """Safe default: a valid reading with no facts, so no delay event is ever invented."""
        return json.dumps(FAKE_READING)


class FakePdfExtractor:
    """Deterministic stand-in: no network, returns `answer` (default: no documents)."""

    model = "fake"

    def __init__(self, answer: str | None = None) -> None:
        self.answer = json.dumps(FAKE_PDF_READING) if answer is None else answer
        self.last_tokens: tuple[int, int] | None = None

    def extract_json_pdfs(
        self,
        system: str,
        user: str,
        pdfs: Sequence[tuple[str, bytes]],
        schema: dict[str, Any],
        timeout_s: float,
    ) -> str:
        return self.answer


class OllamaProvider:
    """Local Ollama server. Generation methods arrive with Phase 3."""

    def __init__(
        self, base_url: str, model: str, timeout_s: float, *, num_ctx: int = NUM_CTX
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.num_ctx = num_ctx
        # (prompt, answer) tokens of the last `extract_json`, as Ollama counts them
        self.last_tokens: tuple[int, int] | None = None

    def status(self) -> ProviderStatus:
        try:
            response = httpx.get(f"{self.base_url}/api/tags", timeout=self.timeout_s)
            response.raise_for_status()
            names = {m.get("name", "") for m in response.json().get("models", [])}
        except (httpx.HTTPError, ValueError, AttributeError, TypeError) as exc:
            return ProviderStatus(False, self.model, False, type(exc).__name__)
        available = self.model in names
        detail = "" if available else f"run `ollama pull {self.model}`"
        return ProviderStatus(True, self.model, available, detail)

    def rephrase(self, text: str, language: str) -> str:
        """One /api/generate call. The caller checks facts and falls back to the template."""
        response = httpx.post(
            f"{self.base_url}/api/generate",
            json={"model": self.model, "prompt": rephrase_prompt(text, language), "stream": False},
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        return str(response.json().get("response", "")).strip()

    def chat(
        self, messages: list[Message], tools: list[dict[str, Any]], timeout_s: float
    ) -> ChatReply:
        """One /api/chat call (stream off). Errors (HTTP, timeout, bad JSON) propagate: the
        assistant loop turns them into a fallback to the rules."""
        response = httpx.post(
            f"{self.base_url}/api/chat",
            json={
                "model": self.model,
                "messages": messages,
                "tools": tools,
                "stream": False,
                "options": {"temperature": 0},
            },
            timeout=timeout_s,
        )
        response.raise_for_status()
        message = response.json().get("message") or {}
        calls = tuple(_tool_request(c) for c in message.get("tool_calls") or ())
        return ChatReply(content=str(message.get("content") or "").strip(), tool_calls=calls)

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        """One /api/chat call with `format` = the schema, as silver's llm_v3.py `ask()`:
        temperature 0, keep_alive 1h, `num_ctx` from the config (6,144 body only as silver's,
        16,384 with PDFs: Ollama cuts a longer prompt without an error). Keeps Ollama's
        token counts in `last_tokens`. Errors propagate; the caller records them."""
        self.last_tokens = None
        response = httpx.post(
            f"{self.base_url}/api/chat",
            json={
                "model": self.model,
                "stream": False,
                "format": schema,
                "keep_alive": "1h",
                "options": {"temperature": 0, "num_ctx": self.num_ctx},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=timeout_s,
        )
        response.raise_for_status()
        body = response.json()
        if "prompt_eval_count" in body:
            self.last_tokens = (int(body["prompt_eval_count"]), int(body.get("eval_count", 0)))
        message = body.get("message") or {}
        return str(message.get("content") or "")


def _tool_request(raw: Any) -> ToolRequest:
    """Ollama sends `arguments` as an object; OpenAI-style servers as a JSON string."""
    function = raw.get("function", {}) if isinstance(raw, dict) else {}
    name = str(function.get("name", ""))
    args = function.get("arguments", {})
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            return ToolRequest(name, None)
    return ToolRequest(name, args if isinstance(args, dict) else None)


def tool_schema(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """One tool in the Ollama / OpenAI function format."""
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


def build_provider(settings: ProviderSettings) -> FakeProvider | OllamaProvider:
    """`LLM_PROVIDER=ollama` uses the local server; anything else uses the fake provider."""
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings.ollama_url, settings.llm_model, settings.llm_timeout_s)
    return FakeProvider()
