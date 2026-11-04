"""Draft text for a follow-up: the template filled from facts, optionally reworded by the LLM.

The LLM may only change wording. `check_rephrase` accepts its text only if every number-bearing
token of the template (order, line, item, quantity, dates) is still there and no new one was
added; otherwise the plain template is used and the reason is kept for the audit trail.
"""

import re
from dataclasses import dataclass
from typing import Literal

from innova_agent.llm.provider import LLMProvider
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel.domain import LineView

# Any token containing a digit: 25/06485, CMP-1000, 50, 30/06/2025, 2025, …
_TOKEN = re.compile(r"[\w/.·-]*\d[\w/.·-]*")
_DATE_WITH_MONTH = re.compile(r"\b\d{1,2} [A-Z][a-z]{2,8} \d{4}\b")


@dataclass(frozen=True)
class Draft:
    subject: str
    body: str
    source: Literal["llm", "template"]
    fallback_reason: str | None = None


def _tokens(text: str) -> set[str]:
    return {t.rstrip(".,:;)") for t in _TOKEN.findall(text)}


def check_rephrase(template: str, text: str) -> str | None:
    """None when `text` keeps exactly the template's facts, else the reason it is refused."""
    if not text.strip():
        return "empty text"
    required, found = _tokens(template), _tokens(text)
    for token in sorted(required - found):
        return f"fact missing: {token}"
    for token in sorted(found - required):
        return f"new number: {token}"
    for day in _DATE_WITH_MONTH.findall(template):
        if day not in text:
            return f"fact missing: {day}"
    return None


def compose(
    view: LineView, trigger: fu.Trigger, language: fu.Language, provider: LLMProvider
) -> Draft:
    subject, body = fu.render(view, trigger, language)
    try:
        reworded = provider.rephrase(body, language)
    except Exception as exc:  # any provider failure → plain template, never a broken draft
        return Draft(subject, body, "template", f"provider error: {type(exc).__name__}")
    reason = check_rephrase(body, reworded)
    if reason is not None:
        return Draft(subject, body, "template", reason)
    return Draft(subject, reworded, "llm")


def compose_reply(view: LineView, language: fu.Language, provider: LLMProvider) -> Draft:
    """Suggested answer to a supplier (Inbox): same rule — reworded only if facts survive."""
    body = fu.suggested_reply(view, language)
    try:
        reworded = provider.rephrase(body, language)
    except Exception as exc:  # provider failure → template
        return Draft("", body, "template", f"provider error: {type(exc).__name__}")
    reason = check_rephrase(body, reworded)
    return Draft("", body, "template", reason) if reason else Draft("", reworded, "llm")
