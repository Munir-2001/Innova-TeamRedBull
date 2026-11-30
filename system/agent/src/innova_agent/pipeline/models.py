# Step 9 · Proposal: shapes of the daily run and the ranking key (urgency, worst margin, priority).
# Input -> output: -> DailyRun, DayItem, rank_key.
# Called by: pipeline/run.py, the API.
"""Shapes of the daily run (docs/reference/agent-plan.md §4, flows 1 and 2; #11).

`run_daily_triage(as_of)` produces one `DailyRun`: the day's items, each an announced delay
(an email) or a predicted-late PO line (the weekly risk list), both pushed through the same
chain of tools in the fixed order. Items are ranked by urgency, then margin, then priority.
The two engine tables of the run (`impact_events`, `impact_links`, docs/reference/data-contract.md
B4) are kept as Arrow tables on the run, the only impact tables the UI reads.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field

from innova_agent.tools.models import (
    Confidence,
    DraftSupplierEmailOutput,
    EventRecord,
    ExpectedArrivalOutput,
    ImpactOutput,
    ProposeActionOutput,
    StockAndSupplyOutput,
    SupplierHistoryOutput,
    Urgency,
)
from steps.s03_po_line.groups import PLANNER_GROUPS, PlannerGroup
from steps.s08_supplier_score.predicted import PredictedLine

Source = Literal["announced", "predicted"]
"""`announced` = a supplier email (delay_events); `predicted` = a PO line from `risk_scores`."""

PIPELINE_TOOL_ORDER = (
    "expected_arrival",
    "stock_and_supply",
    "impact",
    "supplier_history",
    "propose_action",
    "draft_supplier_email",
)
"""Flow (2): the fixed order per item; the draft only when the action needs one and the link
confidence is high."""

TRIAGE_TOOL_ORDER = ("read_email", "find_po_line")
"""Flow (1): per new email of the day."""

URGENCY_RANK: dict[str, int] = {"High": 0, "Medium": 1, "Low": 2}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PromiseMark(Strict):
    """The PO line's confirmed promise recorded in our database (`confirmed_promise`), as known
    at the item's day: the newest confirmation sent on or before it whose newest action is
    `confirmed` (`promise_overlay.mark`)."""

    doc_id: str = Field(description="the confirmation: email id and document number")
    sent_date: date = Field(description="the confirmation email's day")
    confirmed_date: date | None
    confirmed_qty: float | None
    source: Literal["auto", "planner"]
    late: bool = Field(description="the confirmed date is later than the original promise")
    case: bool = Field(description="this item is the delay case made from the confirmation")


class DayItem(Strict):
    """One row of Today: an announced delay or a predicted-late line, after the chain."""

    key: str = Field(description="`announced-<event_id>` or `predicted-<event_id>`")
    source: Source
    event_id: int = Field(description="the night's row number: display and parity only")
    event_key: str = Field(
        description="stable across nights (`steps.shared.engine.keys`); decisions are keyed by it"
    )
    as_of: date
    event: EventRecord = Field(description="the engine's event row (a pseudo-event when predicted)")
    predicted: PredictedLine | None = None
    link_confidence: Confidence
    link_by_hand: bool = Field(description="true when the link needs a planner (medium/low)")
    group: PlannerGroup = Field(
        description="late / confirmed / open_question, from the event's dates "
        "(`steps.s03_po_line.groups`)"
    )
    arrival: ExpectedArrivalOutput
    supply: StockAndSupplyOutput
    impact: ImpactOutput
    supplier: SupplierHistoryOutput
    proposal: ProposeActionOutput
    draft: DraftSupplierEmailOutput | None = None
    tools_called: tuple[str, ...] = Field(description="tool names in call order")
    promise: PromiseMark | None = Field(
        default=None, description="the PO line's recorded confirmed promise, if any"
    )

    @property
    def urgency(self) -> Urgency:
        return self.proposal.urgency

    @property
    def margin(self) -> float | None:
        """Worst customer slack (days); None when no customer line is late."""
        return self.impact.summary.worst_slack

    @property
    def priority(self) -> float:
        return self.proposal.priority


class TriageItem(Strict):
    """Flow (1) output: one email of the day and where its lines landed."""

    email_id: str
    as_of: date
    event_ids: tuple[int, ...]
    link_confidence: Confidence
    link_by_hand: bool
    tools_called: tuple[str, ...]


class RunSummary(Strict):
    as_of: date
    announced: int
    predicted: int
    link_by_hand: int
    by_urgency: dict[str, int]
    by_proposal: dict[str, int]
    by_group: dict[str, int] = Field(description="every planner group, 0 included")
    risk_scoring_date: date | None = Field(description="the Monday the predicted list came from")
    risk_selection: str = Field(description="`top_k=50` or `p_min=0.6`")


def group_counts(items: Iterable[DayItem]) -> dict[str, int]:
    """Items per planner group, every group listed (0 included) in display order."""
    counts = Counter(i.group for i in items)
    return {g: counts[g] for g in PLANNER_GROUPS}


def rank_key(item: DayItem) -> tuple[int, float, float, str]:
    """Urgency first, then the worst margin (most negative first; no late customer last), then
    priority descending, then the key for a stable order."""
    margin = item.margin if item.margin is not None else float("inf")
    return (URGENCY_RANK[item.urgency], margin, -item.priority, item.key)


@dataclass(frozen=True)
class DailyRun:
    """`run_daily_triage(as_of)`: ranked items, the triage list, the summary and the two engine
    tables (shapes of `reference.schema.IMPACT_EVENT_COLUMNS` / `IMPACT_LINK_COLUMNS`, with the
    predicted pseudo-events included under their own event ids)."""

    as_of: date
    items: tuple[DayItem, ...]  # ranked with `rank_key`
    triage: tuple[TriageItem, ...]
    summary: RunSummary
    impact_events: pa.Table
    impact_links: pa.Table
