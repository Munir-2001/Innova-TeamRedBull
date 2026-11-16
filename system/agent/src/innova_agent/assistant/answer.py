"""`answer(ctx, item, question)`: the rule-based assistant (docs/reference/agent-plan.md §4 flow 3
fallback).

The router picks the kind, the fixed tool sequence runs through `registry.call` (so every call is
traced, hashes only), a template renders the answer and the validator checks its numbers:

- why       -> `propose_action` on the day's impact, supply and supplier history
- what_if   -> `expected_arrival` (current), `impact` with the what-if arrivals, `propose_action`
               on that impact; "now" is the day's run, "after" is the tools' answer
- customers -> `impact` (current); the late customer lines, most late first, at most 10
- unknown   -> a help text; no tool call

Nothing is written and nothing is sent: the tools called here are read-only.
"""

from collections.abc import Callable
from datetime import date
from typing import Any

from pydantic import BaseModel

from innova_agent.assistant import templates as tpl
from innova_agent.assistant.models import AssistantAnswer, FactValue, ToolCall, WhatIfRequest
from innova_agent.assistant.router import Kind, Language, classify, language
from innova_agent.assistant.validate import check
from innova_agent.assistant.what_if import WhatIfSpec, arrival_parts, parse_what_if
from innova_agent.pipeline.models import DayItem
from innova_agent.tools import registry
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    ExpectedArrivalOutput,
    ImpactLink,
    ImpactOutput,
    ProposeActionOutput,
    ToolErrorOutput,
)

MAX_LISTED = 10
WHAT_IF_MODE = "announced"
"""The what-if arrivals are taken as given: no ship days and no re-slip are added to them."""

Facts = dict[str, FactValue]


class ToolRefused(Exception):
    def __init__(self, tool: str, error: str) -> None:
        super().__init__(f"{tool}: {error}")
        self.tool = tool
        self.error = error


class _Session:
    """The tool calls of one answer: the registry call, the shown input, the outputs to check."""

    def __init__(self, ctx: ToolContext, item: DayItem) -> None:
        self.ctx = ctx
        self.item = item
        self.calls: list[ToolCall] = []
        self.outputs: list[BaseModel] = []
        self.extra: list[int] = []

    def call[Out: BaseModel](
        self,
        name: str,
        payload: dict[str, Any],
        out: type[Out],
        shown: dict[str, Any] | None = None,
    ) -> Out:
        result = registry.call(self.ctx, name, payload)
        self.calls.append(ToolCall(name=name, input=shown if shown is not None else payload))
        if isinstance(result, ToolErrorOutput):
            raise ToolRefused(name, result.error)
        if not isinstance(result, out):
            raise ToolRefused(name, type(result).__name__)
        self.outputs.append(result)
        return result

    def use(self, *outputs: BaseModel) -> None:
        """Outputs of the day's run (tool outputs too) that the answer quotes."""
        self.outputs.extend(outputs)

    def propose(self, impact: ImpactOutput, impact_label: str) -> ProposeActionOutput:
        """`propose_action` on `impact` with the day's supply and supplier history."""
        payload = {
            "impact": impact.model_dump(mode="json"),
            "supply": self.item.supply.model_dump(mode="json"),
            "supplier": self.item.supplier.model_dump(mode="json"),
        }
        shown = {
            "impact": f"output of {impact_label}",
            "supply": "output of stock_and_supply (day's run)",
            "supplier": "output of supplier_history (day's run)",
        }
        return self.call("propose_action", payload, ProposeActionOutput, shown)


# ---- why ---------------------------------------------------------------------------------------
def _why(s: _Session, lang: Language) -> tuple[str, Facts]:
    proposal = s.propose(s.item.impact, "impact (day's run)")
    summary = s.item.impact.summary
    s.use(s.item.impact)
    text = tpl.why(
        lang,
        proposal.urgency,
        proposal.action,
        proposal.reason,
        proposal.trace,
        summary,
        proposal.priority,
    )
    facts: Facts = {
        "urgency": proposal.urgency,
        "action": proposal.action,
        "customer_lines_late": summary.customer_lines_hit,
        "worst_margin_days": summary.worst_slack,
        "max_delay_days": summary.max_delay_days,
        "priority": proposal.priority,
    }
    return text, facts


# ---- what if -----------------------------------------------------------------------------------
def _spec(question: str, explicit: WhatIfRequest | None, as_of: date) -> WhatIfSpec | None:
    if explicit is not None:
        return WhatIfSpec(on=explicit.date, qty=explicit.qty, fraction=explicit.fraction)
    return parse_what_if(question, as_of)


def _what_if(s: _Session, lang: Language, spec: WhatIfSpec) -> tuple[str, Facts]:
    item = s.item
    current = s.call(
        "expected_arrival",
        {"event_id": item.event_id, "mode": item.arrival.mode},
        ExpectedArrivalOutput,
    )
    parts = arrival_parts(spec, current)
    after = s.call(
        "impact",
        {
            "event_id": item.event_id,
            "mode": WHAT_IF_MODE,
            "arrivals": [p.model_dump(mode="json") for p in parts],
        },
        ImpactOutput,
    )
    after_p = s.propose(after, "impact (what-if)")
    s.use(item.impact, item.proposal)
    before = tpl.Outcome(
        current.arrivals, item.impact.summary, item.proposal.action, item.proposal.urgency
    )
    outcome = tpl.Outcome(after.arrivals, after.summary, after_p.action, after_p.urgency)
    facts: Facts = {
        "arrivals_now": tpl.parts_text(current.arrivals, "en"),
        "arrivals_what_if": tpl.parts_text(after.arrivals, "en"),
        "customer_lines_late_now": item.impact.summary.customer_lines_hit,
        "customer_lines_late_what_if": after.summary.customer_lines_hit,
        "demands_hit_now": item.impact.summary.demands_hit,
        "demands_hit_what_if": after.summary.demands_hit,
        "worst_margin_days_now": item.impact.summary.worst_slack,
        "worst_margin_days_what_if": after.summary.worst_slack,
        "action_now": item.proposal.action,
        "action_what_if": after_p.action,
        "urgency_now": item.proposal.urgency,
        "urgency_what_if": after_p.urgency,
    }
    return tpl.what_if(lang, before, outcome), facts


# ---- which customers ---------------------------------------------------------------------------
def late_lines(links: tuple[ImpactLink, ...]) -> list[tpl.LateLine]:
    """The late customer lines (hit and slack < 0, as the engine counts them), one per customer
    line with its worst slack, most late first."""
    worst: dict[tuple[str | None, str | None, str | None], ImpactLink] = {}
    for link in links:
        if not link.hit or (link.customer_slack or 0) >= 0:
            continue
        key = (link.ca, link.cn, link.cr)
        kept = worst.get(key)
        if kept is None or (link.customer_slack or 0) < (kept.customer_slack or 0):
            worst[key] = link
    rows = [
        tpl.LateLine(
            customer=link.customer,
            line="/".join(p or "—" for p in key),
            due=link.customer_due,
            slack=float(link.customer_slack or 0),
        )
        for key, link in worst.items()
    ]
    return sorted(rows, key=lambda r: (r.slack, r.due or date.max, r.line))


def _customers(s: _Session, lang: Language) -> tuple[str, Facts]:
    impact = s.call(
        "impact", {"event_id": s.item.event_id, "mode": s.item.arrival.mode}, ImpactOutput
    )
    late = late_lines(impact.links)
    shown = tuple(late[:MAX_LISTED])
    more = len(late) - len(shown)
    s.extra.extend((len(late), more))
    text = tpl.customers(lang, impact.as_of, len(late), shown, more)
    facts: Facts = {
        "customer_lines_late": len(late),
        "customers_late": impact.summary.customers_hit,
        "listed": len(shown),
        "more": more,
    }
    return text, facts


# ---- entry point -------------------------------------------------------------------------------
def _route(
    question: str, explicit: WhatIfRequest | None, default_lang: Language
) -> tuple[Kind, Language]:
    kind: Kind = "what_if" if explicit is not None else classify(question)
    return kind, language(question, default_lang)


def answer(
    ctx: ToolContext,
    item: DayItem,
    question: str,
    what_if: WhatIfRequest | None = None,
    as_of: date | None = None,
    lang: Language = "en",
) -> AssistantAnswer:
    """The rule-based answer to `question` on `item` (see the module doc). `what_if` fields
    override the question's date and share; `as_of` (default the item's) anchors relative dates;
    `lang` (the UI language) is the answer's language when the question's is ambiguous."""
    kind, lang = _route(question, what_if, lang)
    day = as_of or item.as_of
    session = _Session(ctx, item)
    estimated = item.source == "predicted" or item.arrival.estimated
    text, facts = _render(session, kind, lang, question, what_if, day)
    if kind == "what_if" and session.calls:
        estimated = True
    return AssistantAnswer(
        kind=kind,
        text=text,
        language=lang,
        tools_called=tuple(session.calls),
        numbers_ok=check(text, session.outputs, session.extra),
        facts=facts,
        as_of=day,
        key=item.key,
        estimated=estimated,
    )


def _render(
    s: _Session,
    kind: Kind,
    lang: Language,
    question: str,
    explicit: WhatIfRequest | None,
    day: date,
) -> tuple[str, Facts]:
    handlers: dict[Kind, Callable[[], tuple[str, Facts]]] = {
        "why": lambda: _why(s, lang),
        "customers": lambda: _customers(s, lang),
        "unknown": lambda: (tpl.help_text(lang), {}),
    }
    if kind == "what_if":
        spec = _spec(question, explicit, day)
        if spec is None:
            return tpl.ask_for_date(lang), {}
        handlers["what_if"] = lambda: _what_if(s, lang, spec)
    try:
        return handlers[kind]()
    except ToolRefused as refused:
        return tpl.tool_refused(lang, refused.tool, refused.error), {}
