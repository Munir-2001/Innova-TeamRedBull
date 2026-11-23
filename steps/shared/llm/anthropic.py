"""PDF reader on the Anthropic API, for the order confirmations feature only (not the delays).

Off by default: `build_pdf_extractor` returns `FakePdfExtractor` unless it is asked for
"anthropic" with an API key. The delay pipeline keeps `provider.py` (Ollama or fake) unchanged.

`PdfJsonExtractor` mirrors `JsonExtractor`: one reading constrained by a JSON schema, raw JSON
text back. The PDFs travel as base64 `document` blocks; the schema is enforced by forcing a single
tool whose `input_schema` is the schema, and the tool's input is the answer.

The API key never appears in a log, an exception or a repr: it is kept in a private attribute and
only put in the request header.
"""

import base64
import json
from collections.abc import Sequence
from typing import Any, Literal, Protocol

import httpx

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
DEFAULT_MODEL = "claude-haiku-5-5"
TOOL_NAME = "record_reading"
# Output cap per reading. Claude Haiku 5.5 allows up to 128K output tokens on the synchronous
# Messages API (docs: about-claude/models/overview); 16000 keeps a non-streaming call well inside
# HTTP timeouts and leaves room for a long confirmation (8192 cut one of ~42 lines).
DEFAULT_MAX_TOKENS = 16000

# What `FakePdfExtractor` answers by default: a valid reading with no documents (nothing invented).
FAKE_PDF_READING: dict[str, Any] = {"documents": []}


ExtractionFailure = Literal["max_tokens", "refusal", "no_tool_use"]


class PdfExtractionError(RuntimeError):
    """The API answered, but not with a usable reading (no tool call, refusal, cut-off answer).
    `reason` says which, without any text of the document or the answer."""

    def __init__(self, message: str, reason: ExtractionFailure = "no_tool_use") -> None:
        super().__init__(message)
        self.reason: ExtractionFailure = reason


class HttpPoster(Protocol):
    """The part of httpx the extractor uses: the `httpx` module itself or an `httpx.Client`."""

    def post(
        self, url: str, *, headers: dict[str, str], json: Any, timeout: float
    ) -> httpx.Response: ...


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


class AnthropicPdfExtractor:
    """One POST to the Messages API per reading, with httpx (no `anthropic` package).

    No `temperature`: Claude Haiku 5.5 rejects any value but the default with a 400. The answer is
    pinned by the forced tool and its schema instead. Errors (HTTP status, timeout, no tool call)
    propagate, as in `OllamaProvider`; the caller records them.
    """

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        timeout_s: float = 120.0,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        *,
        client: HttpPoster | None = None,
        url: str = API_URL,
    ) -> None:
        if not api_key:
            raise ValueError("an API key is required")
        self._api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.max_tokens = max_tokens
        self._client: HttpPoster = client if client is not None else httpx
        self._url = url
        # (input, output) tokens of the last call, as the API counts them
        self.last_tokens: tuple[int, int] | None = None

    def __repr__(self) -> str:
        return f"AnthropicPdfExtractor(model={self.model!r}, max_tokens={self.max_tokens})"

    def extract_json_pdfs(
        self,
        system: str,
        user: str,
        pdfs: Sequence[tuple[str, bytes]],
        schema: dict[str, Any],
        timeout_s: float,
    ) -> str:
        self.last_tokens = None
        response = self._client.post(
            self._url,
            headers={
                "x-api-key": self._api_key,
                "anthropic-version": API_VERSION,
                "content-type": "application/json",
            },
            json=self._payload(system, user, pdfs, schema),
            timeout=timeout_s,
        )
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage") or {}
        if "input_tokens" in usage:
            self.last_tokens = (int(usage["input_tokens"]), int(usage.get("output_tokens", 0)))
        stop = body.get("stop_reason")
        if stop == "refusal":
            raise PdfExtractionError("no usable reading: stop_reason=refusal", "refusal")
        if stop == "max_tokens":
            raise PdfExtractionError("no usable reading: stop_reason=max_tokens", "max_tokens")
        for block in body.get("content") or ():
            if block.get("type") == "tool_use" and block.get("name") == TOOL_NAME:
                return json.dumps(block.get("input") or {})
        raise PdfExtractionError(f"no tool_use in the response: stop_reason={stop}", "no_tool_use")

    def _payload(
        self,
        system: str,
        user: str,
        pdfs: Sequence[tuple[str, bytes]],
        schema: dict[str, Any],
    ) -> dict[str, Any]:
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
            "model": self.model,
            "max_tokens": self.max_tokens,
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


def build_pdf_extractor(
    provider: str, api_key: str | None, model: str, timeout_s: float
) -> PdfJsonExtractor:
    """`provider="anthropic"` with a non-empty key uses the API; anything else uses the fake."""
    if provider == "anthropic" and api_key and api_key.strip():
        return AnthropicPdfExtractor(api_key.strip(), model=model, timeout_s=timeout_s)
    return FakePdfExtractor()
