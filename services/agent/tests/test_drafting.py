"""Drafts: template filled from facts; an LLM rephrase is used only if every fact is unchanged."""

from datetime import date

import pytest

from innova_agent.drafting import check_rephrase, compose
from innova_agent.llm.provider import FakeProvider
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import build_view
from tests.readmodel_helpers import DATA_END, email, facts

VIEW = build_view(
    facts(email(1, date(2025, 6, 4), new_date=date(2025, 7, 7))),
    date(2025, 6, 10),
    DATA_END,
    RulesConfig(),
)


class Replace:
    """Fake LLM that applies one substitution (to simulate a model changing a fact)."""

    model = "replace"

    def __init__(self, old: str, new: str) -> None:
        self.old, self.new = old, new

    def rephrase(self, text: str, language: str) -> str:
        return text.replace(self.old, self.new)


class Broken:
    model = "broken"

    def rephrase(self, text: str, language: str) -> str:
        raise TimeoutError("model busy")


@pytest.mark.parametrize("language", ["it", "en"])
def test_fake_rephrase_keeps_facts_and_is_used(language: str) -> None:
    draft = compose(VIEW, "promise_after_need", language, FakeProvider())  # type: ignore[arg-type]
    assert draft.source == "llm" and draft.fallback_reason is None
    for fact in ("25/06485", "CMP-1000", "50"):
        assert fact in draft.body


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("CMP-1000", "CMP-1001", "fact missing"),
        ("50", "500", "fact missing"),
        ("30/06/2025", "03/07/2025", "fact missing"),
        ("Grazie", "Grazie, consegna garantita entro 2 giorni", "new number"),
    ],
)
def test_changed_facts_fall_back_to_the_template(old: str, new: str, reason: str) -> None:
    draft = compose(VIEW, "promise_after_need", "it", Replace(old, new))  # type: ignore[arg-type]
    assert draft.source == "template"
    assert draft.fallback_reason is not None and reason in draft.fallback_reason


def test_provider_errors_fall_back_to_the_template() -> None:
    draft = compose(VIEW, "no_reply", "en", Broken())  # type: ignore[arg-type]
    assert (draft.source, draft.fallback_reason) == ("template", "provider error: TimeoutError")


def test_check_accepts_reordered_wording() -> None:
    template = "Order 25/00006485 line 1, item CMP-1000, quantity 50, need by 30 June 2025."
    reworded = "We need 50 pcs of item CMP-1000 (order 25/00006485 line 1) by 30 June 2025."
    assert check_rephrase(template, reworded) is None


def test_suggested_reply_goes_through_the_same_facts_check() -> None:
    from innova_agent.drafting import compose_reply

    ok = compose_reply(VIEW, "en", FakeProvider())
    assert ok.source == "llm" and ok.body.startswith("Good morning,")
    bad = compose_reply(VIEW, "it", Replace("CMP-1000", "CMP-9"))  # type: ignore[arg-type]
    assert bad.source == "template" and "fact missing" in (bad.fallback_reason or "")
