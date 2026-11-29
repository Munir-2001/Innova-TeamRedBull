"""The confirmation reply draft (`tools/draft_confirmation_reply.py`) and its agent
(`agents/reply.py`): the provider's wording kept only when it keeps every number, the template
otherwise (provider error, a lost or new number, the fake provider, a cloud refusal, an agent
error), the numbers check against the plan, and one audit result of names and counts.
Invented values only; no network."""

from datetime import date
from typing import Any, get_args

import pytest

from innova_agent.agents import reply as reply_agent
from innova_agent.agents.base import MemoryAgentAudit
from innova_agent.agents.email import TemplateOnly, email_provider
from innova_agent.agents.reply import FAKE_PROVIDER, REPLY_TOOL, ReplyAgent, ReplyInput
from innova_agent.config import Settings
from innova_agent.tools import draft_confirmation_reply as tool
from steps.s09_proposal.confirmation_plan import (
    Ask,
    AskItem,
    ConfirmationFacts,
    DateImpact,
    ReplyPlan,
    build_plan,
)
from steps.s09_proposal.confirmation_reply import render, sentence
from steps.shared.llm.provider import FakeProvider, ProviderStatus

LATE = DateImpact(
    line_no=1,
    action="chase_and_reconfirm_customers",
    urgency="High",
    prod_orders_hit=3,
    customer_lines_hit=4,
    worst_slack=-6.0,
    partial_qty=None,
    partial_by=None,
    latest_by=date(2025, 3, 20),
)
MISMATCHES: tuple[dict[str, Any], ...] = (
    {"kind": "date", "po_line_no": [1], "po_value": "10/03/2025", "confirmed_value": "30/03/2025"},
    {"kind": "price", "po_line_no": [2], "po_value": "€2.50", "confirmed_value": "€2.75"},
)
PLAN = build_plan(ConfirmationFacts("e-1:0", "mismatched", None, "2025/123", MISMATCHES), {1: LATE})
NOTHING = build_plan(ConfirmationFacts("e-2:0", "matched", None, "2025/124", ()), {})


class Scripted:
    """A provider that answers `rephrase` with `reply(text)` (or raises `error`)."""

    model = "scripted"

    def __init__(self, reply: Any = None, error: Exception | None = None) -> None:
        self.reply, self.error = reply, error

    def status(self) -> ProviderStatus:
        return ProviderStatus(True, self.model, True, "scripted")

    def rephrase(self, text: str, language: str) -> str:
        if self.error is not None:
            raise self.error
        return str(self.reply(text))


def _polite(text: str) -> str:
    return text.replace("Dear supplier,", "Good morning,").replace("Gentile fornitore,", "Salve,")


@pytest.mark.parametrize(
    ("provider", "source", "fallback"),
    [
        (Scripted(_polite), "llm", None),
        (Scripted(lambda t: t + "\nPS: 999 pcs more."), "template", "new number: 999"),
        (
            Scripted(lambda t: t.replace("20/03/2025", "soon")),
            "template",
            "fact missing: 20/03/2025",
        ),
        (Scripted(lambda t: "  "), "template", "empty text"),
        (Scripted(error=TimeoutError()), "template", "provider error: TimeoutError"),
    ],
    ids=["reworded", "new number", "lost date", "empty", "provider error"],
)
@pytest.mark.parametrize("lang", ["it", "en"])
def test_wording_is_kept_only_with_every_number(
    provider: Scripted, source: str, fallback: str | None, lang: str
) -> None:
    out = tool.run(provider, PLAN, lang)  # type: ignore[arg-type]
    subject, body = render(PLAN, lang)  # type: ignore[arg-type]
    assert out.drafted and (out.source, out.fallback_reason) == (source, fallback)
    assert out.subject == subject
    assert out.body == (_polite(body) if source == "llm" else body)
    assert tool.reply_numbers_unknown(f"{out.subject}\n{out.body}", PLAN) == []


def test_the_numbers_check_knows_only_the_plan() -> None:
    assert tool.reply_numbers_unknown("Order 2025/123, line 1: keep 10/03/2025.", PLAN) == []
    # the engine's counts and slack are not the supplier's business
    assert tool.reply_numbers_unknown("It hits 4 lines, slack -6 days, 2026.", PLAN) == [
        "-6",
        "2026",
    ]


def test_a_template_that_fails_the_numbers_check_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool, "render", lambda plan, lang: ("Order 77777", "Dear supplier"))
    out = tool.run(Scripted(lambda t: t), PLAN, "en")
    assert (out.drafted, out.refused_reason, out.body) == (False, tool.REFUSE_NUMBERS, "")


def test_nothing_to_reply_is_refused() -> None:
    out = tool.run(Scripted(lambda t: t), NOTHING, "it")
    assert (out.drafted, out.refused_reason, out.source) == (False, tool.REFUSE_NOTHING, "none")


def test_the_agent_on_the_fake_provider_gives_the_template() -> None:
    audit = MemoryAgentAudit()
    result = ReplyAgent(FakeProvider(), audit).run(ReplyInput(PLAN, "it"))
    out = result.output
    assert (out.source, out.fallback_reason) == ("template", FAKE_PROVIDER)
    assert out.body == render(PLAN, "it")[1]
    assert (result.agent, result.tools_called, result.cloud) == ("email", (REPLY_TOOL,), False)
    [(entity, details)] = audit.rows
    assert entity == "e-1:0"
    assert details["asks"] == ["correct_price", "keep_original_date"]
    assert (details["language"], details["drafted"], details["urgency"]) == ("it", True, "High")
    assert "body" not in details and "subject" not in details
    assert all(isinstance(v, str | int | bool | list | type(None)) for v in details.values())


def test_the_agent_falls_back_to_the_template_on_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = tool.run
    calls: list[str] = []

    def flaky(provider: Any, plan: Any, language: Any) -> Any:
        calls.append(type(provider).__name__)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return real(provider, plan, language)

    monkeypatch.setattr(reply_agent.tool, "run", flaky)
    out = ReplyAgent(Scripted(_polite)).run(ReplyInput(PLAN, "en")).output
    assert calls == ["Scripted", "TemplateOnly"]
    assert (out.source, out.fallback_reason) == ("template", "agent_error")


def test_a_cloud_refusal_gives_the_template() -> None:
    settings = Settings(agent_email_provider="haiku")  # no consent, no key -> refused
    provider = email_provider(settings)
    assert isinstance(provider, TemplateOnly)
    out = ReplyAgent(provider).run(ReplyInput(PLAN, "en")).output
    assert (out.source, out.fallback_reason) == ("template", "cloud_refused")


# Every ask the plan can hold (and every `check_lines` kind), with invented values.
_EVERY_ASK = [
    AskItem(ask="which_order", kind="", po_line_no=(), po_value="", confirmed_value=""),
    *(
        AskItem(
            ask="check_lines", kind=kind, po_line_no=(1,), po_value="IT-A", confirmed_value="IT-B"
        )
        for kind in ("wrong_item", "missing_line", "extra_line")
    ),
    AskItem(
        ask="correct_quantity", kind="quantity", po_line_no=(1,), po_value="10", confirmed_value="8"
    ),
    AskItem(
        ask="correct_price",
        kind="price",
        po_line_no=(2,),
        po_value="€2.50",
        confirmed_value="€2.75",
    ),
    AskItem(
        ask="partial_by_date",
        kind="date",
        po_line_no=(1,),
        po_value="10/03/2025",
        confirmed_value="30/03/2025",
        partial_qty=4.0,
        partial_by=date(2025, 3, 14),
    ),
    AskItem(
        ask="keep_original_date",
        kind="date",
        po_line_no=(1, 2),
        po_value="10/03/2025",
        confirmed_value="30/03/2025",
        latest_by=date(2025, 3, 20),
    ),
    AskItem(
        ask="accept",
        kind="date",
        po_line_no=(3,),
        po_value="10/03/2025",
        confirmed_value="12/03/2025",
    ),
]
_ITALIAN = ("Gentile", "grazie", "chiediamo", "Riga", "Righe", "Cordiali", "Ordine", "ordine")


def test_every_ask_kind_has_both_templates() -> None:
    """The UI asks for the reply in its own language: no ask may lack its English (or Italian)
    standard text."""
    assert {a.ask for a in _EVERY_ASK} == set(get_args(Ask))
    for ask in _EVERY_ASK:
        it, en = sentence(ask, "it"), sentence(ask, "en")
        assert it and en and it != en
        assert not any(word in en for word in _ITALIAN), ask.ask


@pytest.mark.parametrize("po", ["2025/123", None])
def test_the_english_reply_is_english_throughout(po: str | None) -> None:
    asks = tuple(a for a in _EVERY_ASK if a.ask != "which_order") if po else tuple(_EVERY_ASK[:1])
    plan = ReplyPlan(
        id="e-9:0",
        po_number=po,
        replyable=True,
        not_replyable=None,
        asks=asks,
        urgency="Medium",
        why=(),
        impacts=(),
    )
    subject, body = render(plan, "en")
    assert body.startswith("Dear supplier,") and body.rstrip().endswith("Innova Purchasing")
    assert not any(word in f"{subject}\n{body}" for word in _ITALIAN)
