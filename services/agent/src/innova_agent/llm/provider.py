"""LLM provider interface. The LLM only extracts fields and rephrases drafts; it never decides."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import httpx

if TYPE_CHECKING:
    from innova_agent.config import Settings


@dataclass(frozen=True)
class ProviderStatus:
    reachable: bool
    model: str
    model_available: bool
    detail: str = ""


class LLMProvider(Protocol):
    model: str

    def status(self) -> ProviderStatus: ...

    def rephrase(self, text: str, language: str) -> str:
        """Reword a draft politely; facts (codes, numbers, dates) must stay as they are."""
        ...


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

    def rephrase(self, text: str, language: str) -> str:
        """One /api/generate call. The caller checks facts and falls back to the template."""
        target = "Italian" if language == "it" else "English"
        prompt = (
            f"Rewrite this purchasing email in polite, concise {target}. Keep every order "
            "number, item code, quantity and date exactly as written. Do not add facts, "
            f"promises or numbers. Reply with the email text only.\n\n{text}"
        )
        response = httpx.post(
            f"{self.base_url}/api/generate",
            json={"model": self.model, "prompt": prompt, "stream": False},
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        return str(response.json().get("response", "")).strip()


def build_provider(settings: "Settings") -> LLMProvider:
    """`LLM_PROVIDER=ollama` uses the local server; anything else uses the fake provider."""
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings.ollama_url, settings.llm_model, settings.llm_timeout_s)
    return FakeProvider()
