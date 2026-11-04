"""Assistant tool-use evals (`innova-agent eval-assistant`): run the model loop on the cases of
`system/evals/assistant_tools.jsonl` and report, per case, the tools called vs expected, the numbers
check, the fallback and the latency. Aggregates only: no answer text, no names.

`scripted_steps(case, item, day)` turns a case's `expected_tools` into a deterministic script
(one tool call per round, then a final answer worded from the tool messages), so the runner
passes on a laptop without an LLM. The real qwen2.5:14b check runs on silver when the GPU is free.
"""

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from innova_agent.assistant.context import item_data
from innova_agent.assistant.llm_loop import LoopLimits, run_llm
from innova_agent.assistant.router import Kind, Language
from innova_agent.assistant.text import fmt_num
from innova_agent.assistant.what_if import arrival_parts, parse_what_if
from innova_agent.data.base import ChainData
from innova_agent.llm.provider import ChatProvider, ChatReply, Message, ToolRequest
from innova_agent.llm.scripted import ScriptedProvider, Step
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools.context import ToolContext

ProviderName = Literal["scripted", "ollama"]


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    key: str
    as_of: date
    question: str
    language: Language
    expected_tools: tuple[str, ...]
    expected_kind: Kind
    note: str = ""


def load_cases(path: Path) -> list[EvalCase]:
    lines = path.read_text("utf-8").splitlines()
    return [EvalCase.model_validate_json(line) for line in lines if line.strip()]


# ---- the deterministic script -----------------------------------------------------------------
def _args(tool: str, case: EvalCase, item: DayItem, day: date) -> dict[str, Any]:
    event, mode = item.event, item.arrival.mode
    if tool == "impact" and case.expected_kind == "what_if":
        spec = parse_what_if(case.question, day)
        if spec is not None:
            parts = arrival_parts(spec, item.arrival)
            arrivals = [p.model_dump(mode="json") for p in parts]
            return {"event_id": item.event_id, "mode": "announced", "arrivals": arrivals}
    by_tool: dict[str, dict[str, Any]] = {
        "read_email": {"email_id": event.email_id, "as_of": day.isoformat()},
        "find_po_line": {"as_of": day.isoformat(), "order_n": event.po_line.n, "item": event.item},
        "expected_arrival": {"event_id": item.event_id, "mode": mode},
        "stock_and_supply": {
            "item": event.item,
            "as_of": day.isoformat(),
            "exclude": event.po_line.model_dump(mode="json"),
        },
        "impact": {"event_id": item.event_id, "mode": mode},
        "supplier_history": {"supplier": event.po_supplier, "as_of": day.isoformat()},
        "propose_action": {"impact": "latest"},
    }
    return by_tool.get(tool, {})


_PICK: dict[str, tuple[str, ...]] = {
    "propose_action": ("urgency", "action", "priority"),
    "impact": ("summary.customer_lines_hit", "summary.demands_hit", "summary.worst_slack"),
    "expected_arrival": ("delay_days", "arrivals.0.on", "arrivals.0.qty"),
    "supplier_history": ("n_lines", "late_share"),
    "stock_and_supply": ("stock_known",),
    "read_email": ("events.0.new_date",),
    "find_po_line": ("candidates.0.d_original",),
}


def _get(value: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(value, list):
            value = value[int(part)] if int(part) < len(value) else None
        elif isinstance(value, dict):
            value = value.get(part)
        else:
            return None
    return value


def _word(value: Any) -> str | None:
    if value is None or isinstance(value, dict | list):
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    return fmt_num(value) if isinstance(value, int | float) else str(value)


def echo_answer(messages: list[Message], lang: Language) -> ChatReply:
    """A final answer that quotes the tool messages' key fields exactly (the scripted model)."""
    lines = ["Dagli strumenti:" if lang == "it" else "From the tools:"]
    for msg in messages:
        if msg.get("role") != "tool":
            continue
        body = json.loads(str(msg["content"]))
        name = str(msg.get("tool_name", ""))
        words = [(p.split(".")[-1], _word(_get(body, p))) for p in _PICK.get(name, ())]
        shown = ", ".join(f"{k} {w}" for k, w in words if w is not None)
        lines.append(f"- {name}: {shown or 'no answer'}")
    return ChatReply(content="\n".join(lines))


def scripted_steps(case: EvalCase, item: DayItem, day: date) -> list[Step]:
    calls: list[Step] = [
        ChatReply(tool_calls=(ToolRequest(t, _args(t, case, item, day)),))
        for t in case.expected_tools
    ]

    def final(messages: list[Message]) -> ChatReply:
        return echo_answer(messages, case.language)

    return [*calls, final]


# ---- the runner -------------------------------------------------------------------------------
@dataclass(frozen=True)
class CaseResult:
    id: str
    key: str
    tools: tuple[str, ...]
    expected: tuple[str, ...]
    tools_ok: bool
    kind_ok: bool
    language_ok: bool
    numbers_ok: bool
    source: str
    fallback_reason: str | None
    latency_ms: int


ProviderFor = Callable[[EvalCase, DayItem, date], ChatProvider]


def scripted_provider(case: EvalCase, item: DayItem, day: date) -> ChatProvider:
    return ScriptedProvider(scripted_steps(case, item, day), model="scripted")


def _missing(case: EvalCase) -> CaseResult:
    return CaseResult(
        case.id, case.key, (), case.expected_tools, False, False, False, False, "none",
        "unknown_key", 0,
    )  # fmt: skip


def run_case(
    data: ChainData,
    run: DailyRun,
    case: EvalCase,
    provider_for: ProviderFor,
    limits: LoopLimits,
    options: PipelineOptions,
) -> CaseResult:
    item = next((i for i in run.items if i.key == case.key), None)
    if item is None:
        return _missing(case)
    ctx = ToolContext(data=item_data(data, run.as_of, item, options))
    provider = provider_for(case, item, run.as_of)
    started = time.perf_counter()
    ans = run_llm(ctx, item, case.question, provider, limits, as_of=run.as_of)
    latency = int((time.perf_counter() - started) * 1000)
    tools = tuple(c.name for c in ans.tools_called)
    return CaseResult(
        id=case.id,
        key=case.key,
        tools=tools,
        expected=case.expected_tools,
        tools_ok=ans.source == "llm" and tools == case.expected_tools,
        kind_ok=ans.kind == case.expected_kind,
        language_ok=ans.language == case.language,
        numbers_ok=ans.numbers_ok,
        source=ans.source,
        fallback_reason=ans.fallback_reason,
        latency_ms=latency,
    )


def run_eval(
    data: ChainData,
    cases: Iterable[EvalCase],
    provider_for: ProviderFor,
    limits: LoopLimits,
    options: PipelineOptions,
) -> list[CaseResult]:
    runs: dict[date, DailyRun] = {}
    results = []
    for case in cases:
        if case.as_of not in runs:
            runs[case.as_of] = run_daily_triage(data, case.as_of, options)
        results.append(run_case(data, runs[case.as_of], case, provider_for, limits, options))
    return results


def report(results: list[CaseResult], provider: str) -> str:
    """Markdown: one row per case (ids, keys, tool names, flags, latency) and the aggregates."""
    rows = [
        "| case | key | tools called | expected | tools ok | kind ok | numbers ok | source | "
        "fallback | ms |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        rows.append(
            f"| {r.id} | {r.key} | {', '.join(r.tools) or '—'} | {', '.join(r.expected)} | "
            f"{_yn(r.tools_ok)} | {_yn(r.kind_ok)} | {_yn(r.numbers_ok)} | {r.source} | "
            f"{r.fallback_reason or '—'} | {r.latency_ms} |"
        )
    n = len(results)
    lat = sorted(r.latency_ms for r in results) or [0]
    summary = (
        f"provider {provider}: {n} cases; tools match {_count(results, 'tools_ok')}/{n}; "
        f"kind match {_count(results, 'kind_ok')}/{n}; "
        f"language match {_count(results, 'language_ok')}/{n}; "
        f"numbers ok {_count(results, 'numbers_ok')}/{n}; "
        f"fallbacks {sum(r.fallback_reason is not None for r in results)}/{n}; "
        f"latency p50 {lat[len(lat) // 2]} ms, max {lat[-1]} ms"
    )
    return "\n".join([*rows, "", summary, ""])


def _yn(flag: bool) -> str:
    return "yes" if flag else "no"


def _count(results: list[CaseResult], field: str) -> int:
    return sum(bool(getattr(r, field)) for r in results)
