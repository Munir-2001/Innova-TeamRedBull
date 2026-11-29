# Step 9 · Proposal: runs the tools for one item in the fixed order: arrival, supply, impact,
#   supplier history, proposal, draft.
# Input -> output: one event -> DayItem.
# Called by: pipeline/run.py.
"""Flow (2), impact per item in the fixed order (docs/reference/agent-plan.md §4):

`expected_arrival` -> `stock_and_supply` -> `impact` -> `supplier_history` -> `propose_action`
-> `draft_supplier_email` (only when the action is not `accept` and the link confidence is high).

Announced delays and predicted pseudo-events go through exactly the same calls; every call goes
through the registry, so the run leaves one trace per tool in call order."""

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from innova_agent.pipeline.calls import call, dump
from innova_agent.pipeline.models import PIPELINE_TOOL_ORDER, TRIAGE_TOOL_ORDER, DayItem, Source
from innova_agent.tools._common import event_record
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    ArrivalMode,
    Confidence,
    DraftSupplierEmailOutput,
    ExpectedArrivalOutput,
    ImpactOutput,
    Language,
    ProposeActionOutput,
    StockAndSupplyOutput,
    SupplierHistoryOutput,
)
from steps.s03_po_line.groups import planner_group
from steps.s04_new_date.arrival import delayed_arrivals
from steps.s08_supplier_score.predicted import PredictedLine
from steps.shared.engine.schema import EngineConfig

DRAFT_TOOL = "draft_supplier_email"


@dataclass(frozen=True)
class ChainRequest:
    event_id: int
    source: Source
    link_confidence: Confidence
    mode: ArrivalMode
    language: Language
    predicted: PredictedLine | None = None


def needs_draft(action: str, link_confidence: Confidence, source: Source = "announced") -> bool:
    """A draft on a high-confidence link for every action that asks the supplier something.
    Since 29 Nov 2026 "no impact found" (`accept`) asks too (Innova never accepts a delay: confirm
    the date in writing, keep the original if possible), but only on an announced delay: a
    predicted line with no impact has nothing to ask."""
    if link_confidence != "high":
        return False
    return action != "accept" or source == "announced"


def _arrival_and_supply(
    ctx: ToolContext, req: ChainRequest
) -> tuple[ExpectedArrivalOutput, StockAndSupplyOutput]:
    arrival = call(
        ctx,
        "expected_arrival",
        {"event_id": req.event_id, "mode": req.mode},
        ExpectedArrivalOutput,
    )
    event = ctx.data.event(req.event_id)
    assert event is not None  # expected_arrival refuses an unknown id
    supply = call(
        ctx,
        "stock_and_supply",
        {
            "item": event["item"],
            "as_of": event["as_of"].isoformat(),
            "until": None,
            "exclude": dump(arrival.po_line),
        },
        StockAndSupplyOutput,
    )
    return arrival, supply


def _announced_arrival(event: dict[str, Any], cfg: EngineConfig) -> date | None:
    """When the goods arrive by the supplier's own dates: ship days added, the last part of a
    split, no risk re-slip. The planner group compares this with `d_original`: a ship date on
    the promise day still arrives late, and the group must not change with the arrival mode."""
    if event.get("new_date") is None:
        return None
    parts, _base = delayed_arrivals(event, replace(cfg, arrival="announced"), None)
    return max(day for day, _qty in parts)


def run_chain(ctx: ToolContext, req: ChainRequest) -> DayItem:
    """The fixed chain for one event (announced or pseudo) -> its `DayItem`."""
    arrival, supply = _arrival_and_supply(ctx, req)
    event = ctx.data.event(req.event_id)
    assert event is not None
    impact = call(ctx, "impact", {"event_id": req.event_id, "mode": req.mode}, ImpactOutput)
    supplier = call(
        ctx,
        "supplier_history",
        {"supplier": event["po_supplier"], "as_of": event["as_of"].isoformat()},
        SupplierHistoryOutput,
    )
    proposal = call(
        ctx,
        "propose_action",
        {"impact": dump(impact), "supply": dump(supply), "supplier": dump(supplier)},
        ProposeActionOutput,
    )
    record = event_record(event)
    draft: DraftSupplierEmailOutput | None = None
    tools: tuple[str, ...] = PIPELINE_TOOL_ORDER[:-1]
    if needs_draft(proposal.action, req.link_confidence, req.source):
        payload = {"proposal": dump(proposal), "event": dump(record), "language": req.language}
        draft = call(ctx, DRAFT_TOOL, payload, DraftSupplierEmailOutput)
        tools = PIPELINE_TOOL_ORDER
    triage = TRIAGE_TOOL_ORDER if req.source == "announced" else ()
    return DayItem(
        key=f"{req.source}-{req.event_id}",
        source=req.source,
        event_id=req.event_id,
        event_key=record.event_key,
        as_of=event["as_of"],
        event=record,
        predicted=req.predicted,
        link_confidence=req.link_confidence,
        link_by_hand=req.link_confidence != "high",
        group=planner_group(
            record.event_type, _announced_arrival(event, ctx.cfg), record.d_original
        ),
        arrival=arrival,
        supply=supply,
        impact=impact,
        supplier=supplier,
        proposal=proposal,
        draft=draft,
        tools_called=(*triage, *tools),
    )
