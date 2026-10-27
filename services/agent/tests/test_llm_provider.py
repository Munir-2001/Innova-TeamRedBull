import httpx
import pytest

from innova_agent.llm.provider import OllamaProvider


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
