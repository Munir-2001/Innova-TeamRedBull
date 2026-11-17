"""Assistant panel API: `POST /ui/events/{key}/assistant` (docs/reference/agent-plan.md §4 flow 3).

Rule-based by default: the keyword router, the tools through the registry, a template, the
numbers check (`assistant/`). With `ASSISTANT_MODE=llm` and a provider for the Analysis agent
(`agents/factory.analysis_provider`: `LLM_PROVIDER=ollama`, or `AGENT_ANALYSIS_PROVIDER`) the
model loop answers (`assistant/llm_loop.py`) and falls back to the rules on any failure; an
explicit `what_if` body always takes the rules (its fields are exact).

Same day, mode and as_of rules as the impact-events API (`api/events.py`); a predicted item gets
the day's pseudo-event back so its tools can read it. Read-only: nothing is written and nothing
is sent. Nothing is logged here but the registry's tool traces (hashes).
"""

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends

from innova_agent.agents.factory import analysis_provider
from innova_agent.api import events as events_api
from innova_agent.api.deps import require_internal_token
from innova_agent.api.events import DataDep, RunDep, item_of
from innova_agent.assistant.answer import answer
from innova_agent.assistant.context import item_data
from innova_agent.assistant.llm_loop import LoopLimits, run_llm
from innova_agent.assistant.models import AssistantAnswer, AssistantRequest
from innova_agent.config import Settings, get_settings
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ArrivalMode
from steps.shared.llm.provider import ChatProvider


def get_assistant_provider(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ChatProvider | None:
    """The chat provider of the model loop, or None (rules): see `analysis_provider`. With the
    agent settings empty, only `ASSISTANT_MODE=llm` with `LLM_PROVIDER=ollama` returns one."""
    return analysis_provider(settings)


router = APIRouter(tags=["assistant"], dependencies=[Depends(require_internal_token)])


@router.post("/ui/events/{key}/assistant", response_model=AssistantAnswer)
def event_assistant(
    key: str,
    body: AssistantRequest,
    run: RunDep,
    data: DataDep,
    settings: Annotated[Settings, Depends(get_settings)],
    provider: Annotated[ChatProvider | None, Depends(get_assistant_provider)],
    mode: ArrivalMode = "announced",
) -> AssistantAnswer:
    item = item_of(run, key)
    lang = body.lang or "en"
    options = replace(PipelineOptions.from_settings(settings), mode=mode)
    with events_api.lock():
        ctx = ToolContext(data=item_data(data, run.as_of, item, options))
        if provider is None or body.what_if is not None:
            return answer(ctx, item, body.question, body.what_if, as_of=run.as_of, lang=lang)
    # the model loop takes the package lock per tool call, not while the model runs
    limits = LoopLimits.from_settings(settings)
    return run_llm(
        ctx,
        item,
        body.question,
        provider,
        limits,
        as_of=run.as_of,
        guard=events_api.lock,
        lang=lang,
    )
