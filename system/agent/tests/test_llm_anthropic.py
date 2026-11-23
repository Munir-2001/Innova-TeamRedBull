"""AnthropicPdfExtractor with a recording client: no network, no real key, no real data."""

import base64
import json
from typing import Any

import httpx
import pytest

from steps.shared.llm.anthropic import (
    API_URL,
    API_VERSION,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    FAKE_PDF_READING,
    TOOL_NAME,
    AnthropicPdfExtractor,
    FakePdfExtractor,
    PdfExtractionError,
    build_pdf_extractor,
)

KEY = "sk-test-not-a-real-key-123"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"pages": {"type": "integer"}},
    "required": ["pages"],
}
PDFS = [("first.pdf", b"%PDF-1.4 first"), ("second.pdf", b"%PDF-1.4 second")]


def _ok_body(answer: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "content": [{"type": "tool_use", "id": "t1", "name": TOOL_NAME, "input": answer or {}}],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 1234, "output_tokens": 56},
    }


class RecordingClient:
    """Records each POST and answers with a fixed status and body (or raises `error`)."""

    def __init__(
        self, body: dict[str, Any] | None = None, status: int = 200, error: Exception | None = None
    ) -> None:
        self.body, self.status, self.error = body or _ok_body(), status, error
        self.calls: list[dict[str, Any]] = []

    def post(
        self, url: str, *, headers: dict[str, str], json: Any, timeout: float
    ) -> httpx.Response:
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


def _extract(client: RecordingClient, **kw: Any) -> str:
    extractor = AnthropicPdfExtractor(KEY, client=client, **kw)
    return extractor.extract_json_pdfs("SYS", "USER", PDFS, SCHEMA, 7.5)


def test_request_shape() -> None:
    client = RecordingClient()
    _extract(client, max_tokens=999)
    (call,) = client.calls
    assert call["url"] == API_URL
    assert call["timeout"] == 7.5
    assert call["headers"] == {
        "x-api-key": KEY,
        "anthropic-version": API_VERSION,
        "content-type": "application/json",
    }
    payload = call["json"]
    assert payload["model"] == DEFAULT_MODEL == "claude-haiku-5-5"
    assert payload["max_tokens"] == 999
    assert payload["system"] == "SYS"
    # Claude Haiku 5.5 rejects non-default sampling values: none are sent
    assert not {"temperature", "top_p", "top_k"} & payload.keys()
    assert payload["tools"] == [
        {
            "name": TOOL_NAME,
            "description": payload["tools"][0]["description"],
            "input_schema": SCHEMA,
        }
    ]
    assert payload["tool_choice"] == {"type": "tool", "name": TOOL_NAME}


def test_documents_in_order_then_text() -> None:
    client = RecordingClient()
    _extract(client)
    (message,) = client.calls[0]["json"]["messages"]
    assert message["role"] == "user"
    blocks = message["content"]
    assert [b["type"] for b in blocks] == ["document", "document", "text"]
    for block, (name, data) in zip(blocks[:2], PDFS, strict=True):
        assert block["title"] == name
        source = block["source"]
        assert source["type"] == "base64" and source["media_type"] == "application/pdf"
        assert "\n" not in source["data"]
        assert base64.b64decode(source["data"]) == data
    assert blocks[2] == {"type": "text", "text": "USER"}


def test_returns_tool_input_and_tokens() -> None:
    answer = {"pages": 3, "order_refs": ["A-1"]}
    client = RecordingClient(_ok_body(answer))
    extractor = AnthropicPdfExtractor(KEY, client=client)
    raw = extractor.extract_json_pdfs("s", "u", PDFS, SCHEMA, 1)
    assert json.loads(raw) == answer
    assert extractor.last_tokens == (1234, 56)


def test_tool_input_found_after_text_block() -> None:
    body = _ok_body({"pages": 1})
    body["content"].insert(0, {"type": "text", "text": "reading"})
    assert json.loads(_extract(RecordingClient(body))) == {"pages": 1}


def test_http_error_propagates_without_key() -> None:
    client = RecordingClient({"type": "error"}, status=401)
    extractor = AnthropicPdfExtractor(KEY, client=client)
    with pytest.raises(httpx.HTTPStatusError) as info:
        extractor.extract_json_pdfs("s", "u", PDFS, SCHEMA, 1)
    assert KEY not in str(info.value) and KEY not in repr(info.value)


def test_timeout_propagates() -> None:
    client = RecordingClient(error=httpx.ReadTimeout("timed out"))
    with pytest.raises(httpx.TimeoutException):
        _extract(client)


@pytest.mark.parametrize(
    ("content", "stop"),
    [
        ([{"type": "text", "text": "no tool"}], "end_turn"),
        ([], "refusal"),
        ([{"type": "tool_use", "name": TOOL_NAME, "input": {"pages": 1}}], "max_tokens"),
        ([{"type": "tool_use", "name": "other_tool", "input": {}}], "tool_use"),
    ],
)
def test_no_usable_tool_use_is_an_error(content: list[dict[str, Any]], stop: str) -> None:
    body = {
        "content": content,
        "stop_reason": stop,
        "usage": {"input_tokens": 9, "output_tokens": 1},
    }
    extractor = AnthropicPdfExtractor(KEY, client=RecordingClient(body))
    with pytest.raises(PdfExtractionError) as info:
        extractor.extract_json_pdfs("s", "u", PDFS, SCHEMA, 1)
    assert KEY not in str(info.value) and KEY not in repr(info.value)
    assert extractor.last_tokens == (9, 1)  # tokens are kept even when the reading is unusable


def test_key_not_in_repr_or_str() -> None:
    extractor = AnthropicPdfExtractor(KEY, client=RecordingClient())
    assert KEY not in repr(extractor) and KEY not in str(extractor)


def test_empty_key_refused() -> None:
    with pytest.raises(ValueError) as info:
        AnthropicPdfExtractor("")
    assert "key" in str(info.value)


def test_fake_extractor_default_and_answer() -> None:
    fake = FakePdfExtractor()
    assert json.loads(fake.extract_json_pdfs("s", "u", PDFS, SCHEMA, 1)) == FAKE_PDF_READING
    assert FakePdfExtractor('{"x": 1}').extract_json_pdfs("s", "u", [], SCHEMA, 1) == '{"x": 1}'


@pytest.mark.parametrize(
    ("provider", "key", "expected"),
    [
        ("anthropic", KEY, AnthropicPdfExtractor),
        ("anthropic", None, FakePdfExtractor),
        ("anthropic", "", FakePdfExtractor),
        ("anthropic", "   ", FakePdfExtractor),
        ("fake", KEY, FakePdfExtractor),
        ("ollama", KEY, FakePdfExtractor),
    ],
)
def test_build_pdf_extractor(provider: str, key: str | None, expected: type) -> None:
    extractor = build_pdf_extractor(provider, key, "claude-haiku-5-5", 30)
    assert isinstance(extractor, expected)
    assert extractor.model in ("claude-haiku-5-5", "fake")


@pytest.mark.parametrize(
    ("content", "stop", "reason"),
    [
        ([], "refusal", "refusal"),
        (
            [{"type": "tool_use", "name": TOOL_NAME, "input": {"pages": 1}}],
            "max_tokens",
            "max_tokens",
        ),
        ([{"type": "text", "text": "no tool"}], "end_turn", "no_tool_use"),
        ([{"type": "tool_use", "name": "other_tool", "input": {}}], "tool_use", "no_tool_use"),
    ],
)
def test_the_error_says_why(content: list[dict[str, Any]], stop: str, reason: str) -> None:
    body = {
        "content": content,
        "stop_reason": stop,
        "usage": {"input_tokens": 9, "output_tokens": 1},
    }
    extractor = AnthropicPdfExtractor(KEY, client=RecordingClient(body))
    with pytest.raises(PdfExtractionError) as info:
        extractor.extract_json_pdfs("s", "u", PDFS, SCHEMA, 1)
    assert info.value.reason == reason


def test_default_max_tokens_is_16000() -> None:
    client = RecordingClient()
    _extract(client)
    assert client.calls[0]["json"]["max_tokens"] == DEFAULT_MAX_TOKENS == 16000
