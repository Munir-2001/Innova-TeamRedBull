# Step 9 · Proposal: the daily run: the day's announced delays plus the predicted lines, each
#   through the tools in a fixed order, ranked.
# Input -> output: ChainData + as_of -> DailyRun (ranked DayItems, impact tables).
# Called by: the API (/ui/events), make eval-cases, make trace.
"""`run_daily_triage(data, as_of)`: the fixed daily pipeline (docs/reference/agent-plan.md §4, #11).

1. triage (flow 1): the emails sent on `as_of` -> `read_email`, `find_po_line`, link confidence
2. the chain (flow 2) for every announced event of the day, with its email's link confidence
3. the predicted-late lines of the week (`risk_scores`) as pseudo-events, through the same chain
4. ranking (`rank_key`), the summary and the two engine tables

The two tables keep the engine's shapes (`reference.schema.IMPACT_EVENT_COLUMNS` /
`IMPACT_LINK_COLUMNS`), rebuilt from each item's `ImpactOutput`; the `t_*` columns are null here:
the truth stays in the backtest (`reference.run`), never in a daily run.
"""

from collections import Counter
from datetime import date, timedelta
from typing import Any

import pyarrow as pa

from innova_agent.pipeline.chain import ChainRequest, run_chain
from innova_agent.pipeline.models import (
    DailyRun,
    DayItem,
    RunSummary,
    TriageItem,
    group_counts,
    rank_key,
)
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.triage import run_triage
from innova_agent.tools.context import DecisionLog, MemoryDecisionLog, ToolContext, ToolTrace
from innova_agent.tools.impact import LINK_FIELDS, SUMMARY_FIELDS
from steps.s08_supplier_score.predicted import (
    PREDICTED_EVENT_ID_BASE,
    Selected,
    Selection,
    select_predicted,
)
from steps.shared.data.base import ChainData
from steps.shared.data.pseudo_data import WithPseudoEvents
from steps.shared.engine.schema import IMPACT_EVENT_COLUMNS, IMPACT_LINK_COLUMNS, arrow_schema
from steps.shared.llm.provider import FakeProvider, LLMProvider

Columns = tuple[tuple[str, pa.DataType], ...]
NO_SELECTION = Selection(scoring_date=None, lines=())


def _announced(
    ctx: ToolContext, triage: list[TriageItem], options: PipelineOptions
) -> list[DayItem]:
    return [
        run_chain(
            ctx,
            ChainRequest(
                event_id=event_id,
                source="announced",
                link_confidence=t.link_confidence,
                mode=options.mode,
                language=options.draft_language,
            ),
        )
        for t in triage
        for event_id in t.event_ids
    ]


def _predicted(
    ctx: ToolContext, selected: tuple[Selected, ...], options: PipelineOptions
) -> list[DayItem]:
    return [
        run_chain(
            ctx,
            ChainRequest(
                event_id=int(s.event["event_id"]),
                source="predicted",
                link_confidence="high",
                mode=options.mode,
                language=options.draft_language,
                predicted=s.predicted,
            ),
        )
        for s in selected
    ]


def _summary(
    as_of: date, items: list[DayItem], selection: Selection, options: PipelineOptions
) -> RunSummary:
    return RunSummary(
        as_of=as_of,
        announced=sum(i.source == "announced" for i in items),
        predicted=sum(i.source == "predicted" for i in items),
        link_by_hand=sum(i.link_by_hand for i in items),
        by_urgency=dict(sorted(Counter(i.urgency for i in items).items())),
        by_proposal=dict(sorted(Counter(i.proposal.action for i in items).items())),
        by_group=group_counts(items),
        risk_scoring_date=selection.scoring_date,
        risk_selection=options.risk_selection_text,
    )


def _to_table(rows: list[dict[str, Any]], columns: Columns) -> pa.Table:
    """Rows -> Arrow table in the engine's column order (ints become floats where the schema
    says so, as `reference.run` does); missing columns (`t_*`) are null."""
    schema = arrow_schema(columns)
    floats = {name for name, kind in columns if pa.types.is_floating(kind)}
    shaped = [
        {n: float(r[n]) if n in floats and r.get(n) is not None else r.get(n) for n in schema.names}
        for r in rows
    ]
    return pa.Table.from_pylist(shaped, schema=schema)


def engine_tables(items: list[DayItem]) -> tuple[pa.Table, pa.Table]:
    """(impact_events, impact_links) of the run, by event id, in the engine's shapes."""
    ordered = sorted(items, key=lambda i: i.event_id)
    events, links = [], []
    for item in ordered:
        head = {"event_id": item.event_id, "as_of": item.impact.as_of}
        summary = item.impact.summary.model_dump()
        events.append({**head, **{k: summary[k] for k in SUMMARY_FIELDS}})
        for link in item.impact.links:
            dumped = link.model_dump()
            links.append({**head, **{k: dumped[k] for k in LINK_FIELDS}})
    return _to_table(events, IMPACT_EVENT_COLUMNS), _to_table(links, IMPACT_LINK_COLUMNS)


def run_daily_triage(
    data: ChainData,
    as_of: date,
    options: PipelineOptions | None = None,
    provider: LLMProvider | None = None,
    decisions: DecisionLog | None = None,
    traces: list[ToolTrace] | None = None,
) -> DailyRun:
    """The daily run for `as_of` (see the module doc). Reads only what was known at `as_of`;
    writes nothing, sends nothing (drafts are draft only). With `traces`, the registry's
    traces of the run (one per tool call, in call order) are appended to it."""
    options = options or PipelineOptions()
    selection = (
        select_predicted(data, as_of, options) if options.include_predicted else NO_SELECTION
    )
    wrapped = WithPseudoEvents.build(data, [s.event for s in selection.lines])
    ctx = ToolContext(
        data=wrapped,
        provider=provider or FakeProvider(),
        decisions=decisions or MemoryDecisionLog(),
        traces=traces if traces is not None else [],
    )
    triage = run_triage(ctx, as_of)
    items = _announced(ctx, triage, options) + _predicted(ctx, selection.lines, options)
    impact_events, impact_links = engine_tables(items)
    return DailyRun(
        as_of=as_of,
        items=tuple(sorted(items, key=rank_key)),
        triage=tuple(triage),
        summary=_summary(as_of, items, selection, options),
        impact_events=impact_events,
        impact_links=impact_links,
    )


def last_day_with_items(
    data: ChainData, through: date, options: PipelineOptions | None = None
) -> date | None:
    """The last day on or before `through` whose daily run has at least one item, without
    running the chain: a day with an announced event (an email sent that day), or a day whose
    predicted selection keeps a line. None when no day has either.

    Today opens on it: the last complete day of an export can be empty (no email that day and
    every line of the week's risk list already received), and an empty first screen hides that
    the package holds anything. Walks back one day at a time from `through` to the last event
    day; the predicted selection reads only the week's list and the PO lines as of each day."""
    options = options or PipelineOptions()
    last_event: date | None = max(
        (
            e["as_of"]
            for e in data.events()
            if e["as_of"] <= through and int(e["event_id"]) < PREDICTED_EVENT_ID_BASE
        ),
        default=None,
    )
    if not options.include_predicted:
        return last_event
    day = through
    while last_event is None or day > last_event:
        selection = select_predicted(data, day, options)
        if selection.lines:
            return day
        if selection.scoring_date is None:  # no list on or before this day, nor before it
            return last_event
        day -= timedelta(days=1)
    return last_event
