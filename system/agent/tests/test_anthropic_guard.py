"""The conftest guards: no test sees the real key, no request reaches api.anthropic.com."""

import asyncio
import os

import httpx
import pytest

from steps.shared.llm.anthropic import AnthropicPdfExtractor
from tests.conftest import RealAnthropicCallError

FAKE_KEY = "sk-test-not-a-real-key"


def test_key_is_not_in_the_environment() -> None:
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_sync_request_to_anthropic_fails_before_leaving() -> None:
    with pytest.raises(RealAnthropicCallError, match="real Anthropic call in tests"):
        httpx.post("https://api.anthropic.com/v1/messages", json={}, timeout=1)


def test_async_request_to_anthropic_fails_before_leaving() -> None:
    async def call() -> None:
        async with httpx.AsyncClient() as client:
            await client.post("https://api.anthropic.com/v1/messages", json={}, timeout=1)

    with pytest.raises(RealAnthropicCallError):
        asyncio.run(call())


def test_extractor_with_default_client_is_blocked() -> None:
    extractor = AnthropicPdfExtractor(FAKE_KEY)  # default client: the httpx module
    with pytest.raises(RealAnthropicCallError):
        extractor.extract_json_pdfs("s", "u", [("a.pdf", b"%PDF")], {"type": "object"}, 1)


def test_other_hosts_pass_unchanged() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    with httpx.Client(transport=transport) as client:
        assert client.get("https://example.test/x").json() == {"ok": True}
