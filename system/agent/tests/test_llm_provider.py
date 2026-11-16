import httpx
import pytest

from steps.shared.llm import provider as provider_module
from steps.shared.llm.provider import OllamaProvider


class _Resp:
    def __init__(self, payload: dict[str, object], status: int = 200) -> None:
        self._payload, self.status_code = payload, status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "err", request=httpx.Request("GET", "x"), response=httpx.Response(self.status_code)
            )

    def json(self) -> dict[str, object]:
        return self._payload


def test_status_reports_model_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp({"models": [{"name": "m:1"}]}))
    status = OllamaProvider("http://x/", "m:1", 1).status()
    assert status.reachable and status.model_available and status.detail == ""


def test_status_reports_missing_model_with_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp({"models": []}))
    status = OllamaProvider("http://x", "m:1", 1).status()
    assert status.reachable and not status.model_available
    assert "ollama pull m:1" in status.detail


def test_status_reports_unreachable() -> None:
    status = OllamaProvider("http://127.0.0.1:9", "m:1", 0.5).status()
    assert not status.reachable and not status.model_available


def test_status_handles_non_json_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Bad(_Resp):
        def json(self) -> dict[str, object]:
            raise ValueError("not json")

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Bad({}))
    assert OllamaProvider("http://x", "m:1", 1).status().reachable is False


def test_ollama_rephrase_posts_one_generate_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """No network: httpx.post is replaced. The prompt carries the text and the fact rule."""
    seen: dict[str, object] = {}

    class Response:
        def raise_for_status(self) -> None: ...

        def json(self) -> dict[str, str]:
            return {"response": "  reworded  "}

    def fake_post(url: str, json: dict[str, object], timeout: float) -> Response:
        seen.update(url=url, json=json)
        return Response()

    monkeypatch.setattr(provider_module.httpx, "post", fake_post)
    p = provider_module.OllamaProvider("http://ollama:11434/", "qwen2.5:14b", 5.0)
    assert p.rephrase("Order 25/06485", "en") == "reworded"
    assert seen["url"] == "http://ollama:11434/api/generate"
    body = seen["json"]
    assert isinstance(body, dict) and body["model"] == "qwen2.5:14b" and body["stream"] is False
    assert "Order 25/06485" in str(body["prompt"]) and "exactly as written" in str(body["prompt"])


def test_build_provider_defaults_to_fake() -> None:
    from innova_agent.config import Settings
    from steps.shared.llm.provider import FakeProvider, build_provider

    assert isinstance(build_provider(Settings()), FakeProvider)
