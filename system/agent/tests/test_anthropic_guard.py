"""The conftest guards: no test sees the real key, no request reaches api.anthropic.com."""

import asyncio
import os
from datetime import date
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from innova_agent.config import Settings
from innova_agent.machine import cloud_clearance
from steps.confirmations.read import read_confirmation
from steps.shared.llm.haiku import HAIKU_MODEL, HaikuProvider
from tests.conftest import ANTHROPIC_HOST, RealAnthropicCallError, _http_modules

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


def test_real_sdk_client_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider with the real SDK client (no stub): its request stops at the conftest hook.
    The provider turns the hook's error into a `HaikuError` and the reader into a status, so
    the proof is the hook being hit, not an exception."""
    pytest.importorskip("anthropic")
    hits: list[str] = []
    for module in _http_modules():  # the SDK sends through httpx2 from 2.x on
        hook = module.Client.send  # the conftest guard

        def counting(
            self: object, request: httpx.Request, *args: object, _hook: Any = hook, **kw: object
        ) -> object:
            if request.url.host == ANTHROPIC_HOST:
                hits.append(request.url.host)
            return _hook(self, request, *args, **kw)

        monkeypatch.setattr(module.Client, "send", counting)
    settings = Settings.model_validate(
        {
            "cloud_llm_consent": "NDA-test",
            "cloud_llm_agents": "intake",
            "anthropic_api_key": FAKE_KEY,
        }
    )
    provider = HaikuProvider(
        SecretStr(FAKE_KEY), HAIKU_MODEL, cloud_clearance("intake", settings), max_retries=0
    )
    reading = read_confirmation([("a.pdf", b"%PDF-1.4 x")], date(2025, 11, 20), provider, 1)
    assert hits == [ANTHROPIC_HOST]
    assert reading.status == "extractor_error"
    assert (reading.error_type or "").startswith("HaikuError:api:")


def test_other_hosts_pass_unchanged() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    with httpx.Client(transport=transport) as client:
        assert client.get("https://example.test/x").json() == {"ok": True}


def test_httpx2_request_to_anthropic_fails_before_leaving() -> None:
    """The anthropic SDK 2.x sends through httpx2: the guard must cover it too."""
    httpx2 = pytest.importorskip("httpx2")
    with pytest.raises(RealAnthropicCallError, match="real Anthropic call in tests"):
        httpx2.post("https://api.anthropic.com/v1/messages", json={}, timeout=1)
