"""`run_llm(ctx, item, question, provider, limits)`: the model-driven assistant loop
(docs/reference/agent-plan.md §4 flow 3), behind the `ChatProvider` interface.

The model sees only the read-only tools (`READ_ONLY_TOOLS`); every call it asks for is checked
(known, allowed, valid arguments inside the item's scope and as_of), runs through
`registry.call` (traced, hashes only) and goes back to it as a JSON tool message. Its final text
must pass the numbers check (`validate.check`) over every tool output of the loop plus the day's
item outputs. Anything else falls back to the rule-based `answer()`, with `fallback_reason`:

- `timeout`         the wall-clock budget (`limits.timeout_s`) ran out
- `provider_error`  the provider raised (HTTP error, bad JSON, ...)
- `too_many_tools`  the model asked for more than `limits.max_tools` tool calls
- `forbidden_tool`  `draft_supplier_email` or `log_decision`
- `unknown_tool`    a name the registry does not know
- `bad_args`        arguments that do not validate, or outside the item (event, email, as_of)
- `empty_answer`    no tool call and no text
- `numbers_check`   a number of the text is in no tool output

Nothing is written and nothing is sent; nothing is logged but the registry's traces.
"""

import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from innova_agent.assistant.answer import answer
from innova_agent.assistant.models import AssistantAnswer, ToolCall
from innova_agent.assistant.router import Language, classify, language
from innova_agent.assistant.validate import check
from innova_agent.config import Settings
from innova_agent.pipeline.models import DayItem
from innova_agent.tools import registry
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ImpactInput, ImpactOutput, ToolErrorOutput
from steps.shared.llm.provider import ChatProvider, ChatReply, Message, ToolRequest, tool_schema

READ_ONLY_TOOLS: tuple[str, ...] = (
    "read_email",
    "find_po_line",
    "expected_arrival",
    "stock_and_supply",
    "impact",
    "supplier_history",
    "propose_action",
)
FORBIDDEN_TOOLS = frozenset({"draft_supplier_email", "log_decision"})

PROPOSE_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "impact": {
            "type": "string",
            "enum": ["latest", "day"],
            "description": "'latest' = the last impact result of this conversation (default), "
            "'day' = the day's impact",
        }
    },
    "additionalProperties": False,
}
"""`propose_action` takes a whole impact output; the model names one instead of copying it."""

Clock = Callable[[], float]
Guard = Callable[[], AbstractContextManager[Any]]
"""Held around each tool call (the API's DuckDB lock), never while the model thinks."""


@dataclass(frozen=True)
class LoopLimits:
    timeout_s: float = 30.0
    max_tools: int = 6

    @classmethod
    def from_settings(cls, settings: Settings) -> "LoopLimits":
        return cls(settings.assistant_llm_timeout_s, settings.assistant_llm_max_tools)


class Fallback(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def model_tools(names: Sequence[str] = READ_ONLY_TOOLS) -> list[dict[str, Any]]:
    """The tools `names` (an agent's list; default all read-only tools) in the function format
    the model sees. Only read-only tools can be offered: any other name raises ValueError."""
    refused = [name for name in names if name not in READ_ONLY_TOOLS]
    if refused:
        raise ValueError(f"not read-only assistant tools: {', '.join(refused)}")
    out = []
    for name in names:
        spec = registry.TOOLS[name]
        params = (
            PROPOSE_PARAMETERS if name == "propose_action" else spec.input_model.model_json_schema()
        )
        out.append(tool_schema(name, spec.description, params))
    return out


def system_prompt(item: DayItem, day: date, lang: Language) -> str:
    target = "Italian" if lang == "it" else "English"
    po = item.event.po_line
    return (
        "You assist a material planner at an HVAC manufacturer on one supplier delay event.\n"
        "Rules:\n"
        "1. Answer only from the tool results. Call the tools to get facts; never guess.\n"
        "2. Quote every number, date and code exactly as a tool returned it. Do not compute new "
        "numbers (no sums, differences or rounding).\n"
        f"3. Answer in {target}, the language of the question, in at most 6 short plain lines.\n"
        "4. You are read-only: you never send an email, never change an order, a date or the "
        "MRP, and never log a decision.\n"
        "5. For a what-if arrival, call `impact` with `arrivals` (ISO dates), then "
        "`propose_action`.\n"
        "6. If the tools cannot answer, say so without numbers.\n"
        f"Context: as_of {day.isoformat()} (use it as `as_of`; never a later date); "
        f"event_id {item.event_id}; arrival mode {item.arrival.mode}; "
        f"email_id {item.event.email_id}; item {item.event.item}; "
        f"supplier {item.event.po_supplier}; PO line a={po.a} s={po.s} n={po.n} r={po.r}."
    )


def _day_outputs(item: DayItem, day: date) -> list[BaseModel | dict[str, Any]]:
    outs: list[BaseModel | dict[str, Any]] = [
        item.event,
        item.arrival,
        item.supply,
        item.impact,
        item.supplier,
        item.proposal,
        {"as_of": day},
    ]
    if item.predicted is not None:
        outs.append(item.predicted)
    return outs


class _Loop:
    def __init__(
        self,
        ctx: ToolContext,
        item: DayItem,
        day: date,
        limits: LoopLimits,
        guard: Guard,
        default_lang: Language = "en",
    ) -> None:
        self.ctx, self.item, self.day, self.limits, self.guard = ctx, item, day, limits, guard
        self.default_lang: Language = default_lang
        self.calls: list[ToolCall] = []
        self.outputs: list[BaseModel] = []
        self.what_if = False

    # ---- the checks on one requested call -----------------------------------------------------
    def _validated(self, req: ToolRequest) -> dict[str, Any]:
        if req.name in FORBIDDEN_TOOLS:
            raise Fallback("forbidden_tool")
        if req.name not in READ_ONLY_TOOLS:
            raise Fallback("unknown_tool")
        if req.arguments is None:
            raise Fallback("bad_args")
        if req.name == "propose_action":
            return self._propose_payload(req.arguments)
        try:
            parsed = registry.TOOLS[req.name].input_model.model_validate(req.arguments)
        except ValidationError as exc:
            raise Fallback("bad_args") from exc
        self._in_scope(parsed)
        return parsed.model_dump(mode="json", exclude_unset=True)

    def _in_scope(self, parsed: BaseModel) -> None:
        """Only this item's event and email, and nothing after as_of (replay)."""
        values = dict(parsed)
        as_of = values.get("as_of")
        if isinstance(as_of, date) and as_of > self.day:
            raise Fallback("bad_args")
        if values.get("event_id", self.item.event_id) != self.item.event_id:
            raise Fallback("bad_args")
        email = values.get("email_id")
        if email is not None and email != self.item.event.email_id:
            raise Fallback("bad_args")
        if isinstance(parsed, ImpactInput) and parsed.arrivals is not None:
            self.what_if = True

    def _propose_payload(self, args: dict[str, Any]) -> dict[str, Any]:
        which = args.get("impact", "latest")
        if set(args) - {"impact"} or which not in ("latest", "day"):
            raise Fallback("bad_args")
        impacts = [o for o in self.outputs if isinstance(o, ImpactOutput)]
        impact = impacts[-1] if which == "latest" and impacts else self.item.impact
        return {
            "impact": impact.model_dump(mode="json"),
            "supply": self.item.supply.model_dump(mode="json"),
            "supplier": self.item.supplier.model_dump(mode="json"),
        }

    def _shown(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        if name != "propose_action":
            return payload
        latest = any(isinstance(o, ImpactOutput) for o in self.outputs)
        source = "this answer" if latest else "day's run"
        return {
            "impact": f"output of impact ({source})",
            "supply": "output of stock_and_supply (day's run)",
            "supplier": "output of supplier_history (day's run)",
        }

    # ---- one round --------------------------------------------------------------------------
    def run_tools(self, reply: ChatReply, messages: list[Message]) -> None:
        messages.append(
            {
                "role": "assistant",
                "content": reply.content,
                "tool_calls": [
                    {"function": {"name": r.name, "arguments": r.arguments or {}}}
                    for r in reply.tool_calls
                ],
            }
        )
        for req in reply.tool_calls:
            if len(self.calls) >= self.limits.max_tools:
                raise Fallback("too_many_tools")
            payload = self._validated(req)
            with self.guard():
                output = registry.call(self.ctx, req.name, payload)
            self.calls.append(ToolCall(name=req.name, input=self._shown(req.name, payload)))
            if not isinstance(output, ToolErrorOutput):
                self.outputs.append(output)
            messages.append(
                {"role": "tool", "tool_name": req.name, "content": output.model_dump_json()}
            )

    def final(self, text: str, question: str, model: str) -> AssistantAnswer:
        if not text:
            raise Fallback("empty_answer")
        if not check(text, [*self.outputs, *_day_outputs(self.item, self.day)]):
            raise Fallback("numbers_check")
        item = self.item
        return AssistantAnswer(
            kind=classify(question),
            text=text,
            language=language(question, self.default_lang),
            tools_called=tuple(self.calls),
            numbers_ok=True,
            facts={},
            as_of=self.day,
            key=item.key,
            estimated=item.source == "predicted" or item.arrival.estimated or self.what_if,
            source="llm",
            model=model,
        )


def _ask(
    provider: ChatProvider,
    messages: list[Message],
    tools: list[dict[str, Any]],
    remaining: float,
) -> ChatReply:
    if remaining <= 0:
        raise Fallback("timeout")
    try:
        return provider.chat(messages, tools, remaining)
    except (httpx.TimeoutException, TimeoutError) as exc:
        raise Fallback("timeout") from exc
    except Exception as exc:  # any provider failure -> the rules answer
        raise Fallback("provider_error") from exc


def _converse(
    loop: _Loop,
    question: str,
    provider: ChatProvider,
    clock: Clock,
) -> AssistantAnswer:
    started = clock()
    tools = model_tools()
    lang = language(question, loop.default_lang)
    messages: list[Message] = [
        {"role": "system", "content": system_prompt(loop.item, loop.day, lang)},
        {"role": "user", "content": question},
    ]
    while True:
        remaining = loop.limits.timeout_s - (clock() - started)
        reply = _ask(provider, messages, tools, remaining)
        if clock() - started > loop.limits.timeout_s:
            raise Fallback("timeout")
        if not reply.tool_calls:
            return loop.final(reply.content.strip(), question, provider.model)
        loop.run_tools(reply, messages)


def run_llm(
    ctx: ToolContext,
    item: DayItem,
    question: str,
    provider: ChatProvider,
    limits: LoopLimits | None = None,
    as_of: date | None = None,
    clock: Clock = time.monotonic,
    guard: Guard = nullcontext,
    lang: Language = "en",
) -> AssistantAnswer:
    """The model's answer to `question` on `item`, or the rules' answer with `fallback_reason`
    (see the module doc). `as_of` (default the item's) is the replay day; `guard` is held around
    every tool call (and the fallback), not while the model runs. `lang` (the UI language) is
    the answer's language when the question's is ambiguous."""
    day = as_of or item.as_of
    loop = _Loop(ctx, item, day, limits or LoopLimits(), guard, lang)
    try:
        return _converse(loop, question, provider, clock)
    except Fallback as fb:
        with guard():
            rules = answer(ctx, item, question, as_of=day, lang=lang)
        return rules.model_copy(update={"fallback_reason": fb.reason, "model": provider.model})
