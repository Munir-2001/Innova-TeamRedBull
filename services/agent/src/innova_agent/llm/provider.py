"""LLM provider interface. The LLM only extracts fields and rephrases drafts; it never decides."""

from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass(frozen=True)
class ProviderStatus:
    reachable: bool
    model: str
    model_available: bool
    detail: str = ""


class LLMProvider(Protocol):
    model: str

    def status(self) -> ProviderStatus: ...


class OllamaProvider:
    """Local Ollama server. Generation methods arrive with Phase 3."""

    def __init__(self, base_url: str, model: str, timeout_s: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s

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
