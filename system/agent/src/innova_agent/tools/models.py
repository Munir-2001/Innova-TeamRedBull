"""Pydantic input and output models of the nine tools (docs/reference/agent-plan.md §3).

Every output carries `as_of` (the date the answer is valid for) and `sources` (the contract
tables read). Field names copy the contract and engine columns (`contract/schema.py`,
`reference/schema.py`) so a value can be traced back to its table. No output holds a truth
column (`t_*`, backtest only), an email body or a person's name: the contract has none.

The JSON schema of each input model is the tool's schema for the assistant (`registry.py`).
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from steps.s09_proposal.urgency import Urgency as Urgency  # the step's type, re-exported

ArrivalMode = Literal["announced", "with_slip"]
"""`announced` = the supplier's date (+ ship days when it is a ship date); `with_slip` = the
same plus the supplier's p80 re-slip known at as_of (the engine's `risk` arrival mode)."""

Proposal = Literal["accept", "ask_partial", "chase_and_reconfirm_customers", "chase"]
"""Must equal `reference.schema.PROPOSALS` (a test keeps them the same)."""
Language = Literal["it", "en"]
PlannerAction = Literal["accept", "edit", "reject"]
DemandSource = Literal["as_built", "bom"]
CustomerLinkSource = Literal["mrp", "as_built", "none", "bom", "already_shipped"]
Confidence = Literal["high", "medium", "low"]
T2Source = Literal["median", "p80", "none"]
MatchLevel = Literal["event_link", "order_item_lookup", "order_lookup"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ToolOutput(Strict):
    as_of: date
    sources: tuple[str, ...] = Field(description="contract tables the answer was read from")


class PoLineRef(Strict):
    a: str
    s: str = ""
    n: str
    r: str

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.a, self.s, self.n, self.r)


class ArrivalPart(Strict):
    on: date
    qty: float = Field(ge=0)


# ---- read_email ------------------------------------------------------------------------------
class ReadEmailInput(Strict):
    email_id: str
    as_of: date | None = Field(
        default=None, description="refuse the email when it was sent after this date"
    )


class EventRecord(Strict):
    """One delay event as the engine sees it (`reference.schema.EVENT_COLUMNS` minus truth)."""

    event_id: int
    event_key: str = Field(
        description="stable across nights: email|line (+ PO line for order events)"
    )
    email_id: str
    line_no: int
    as_of: date = Field(description="the email's sent date")
    event_type: str
    event_scope: Literal["line", "order"]
    match_confidence: Literal["high", "medium"]
    po_line: PoLineRef
    item: str | None
    po_supplier: str
    qty_used: float | None
    po_qty: float | None
    d_original: date | None
    new_date: date
    date_kind: Literal["arrival", "ship", "unknown"]
    slip_days_vs_original: int | None
    qty_now: float | None = None
    date_now: date | None = None
    qty_later: float | None = None
    date_later: date | None = None
    split_status: str


class ReadEmailOutput(ToolOutput):
    email_id: str
    events: tuple[EventRecord, ...]


# ---- find_po_line ------------------------------------------------------------------------------
class FindPoLineInput(Strict):
    as_of: date
    email_id: str | None = None
    order_n: str | None = Field(default=None, description="PO number `n` (no line)")
    item: str | None = None

    @model_validator(mode="after")
    def _one_way(self) -> "FindPoLineInput":
        if self.email_id is None and self.order_n is None:
            raise ValueError("give email_id, or order_n (with item)")
        return self


class PoLineCandidate(Strict):
    po_line: PoLineRef
    order_code: str | None
    supplier: str
    item: str
    qty: float
    open_qty: float = Field(description="qty minus receipts known at as_of")
    d_order: date
    d_original: date
    match_level: MatchLevel
    match_confidence: Confidence


class FindPoLineOutput(ToolOutput):
    candidates: tuple[PoLineCandidate, ...]


# ---- supplier_history --------------------------------------------------------------------------
class SupplierHistoryInput(Strict):
    supplier: str
    as_of: date


class SupplierHistoryOutput(ToolOutput):
    supplier: str
    n_lines: int = Field(description="lines received before as_of")
    late_share: float | None = Field(description="share received > 7 days after d_original")
    mean_days_late: float | None = Field(description="mean of received - d_original, days")
    p80_reslip_days: float | None = Field(
        description="p80 of received - announced over the supplier's delay events before as_of"
    )
    n_reslip_events: int


# ---- expected_arrival --------------------------------------------------------------------------
class ExpectedArrivalInput(Strict):
    event_id: int
    mode: ArrivalMode = "announced"


class ExpectedArrivalOutput(ToolOutput):
    event_id: int
    mode: ArrivalMode
    po_line: PoLineRef
    d_original: date | None
    arrivals: tuple[ArrivalPart, ...] = Field(description="two parts on a partial split")
    delay_days: int | None = Field(description="last arrival minus d_original")
    shift_days: int = Field(description="ship days plus the re-slip added to the announced date")
    estimated: bool = Field(description="true when anything was added to the supplier's date")


# ---- stock_and_supply --------------------------------------------------------------------------
class StockAndSupplyInput(Strict):
    item: str
    as_of: date
    until: date | None = Field(default=None, description="keep lines due on or before this")
    exclude: PoLineRef | None = Field(
        default=None,
        description="the delayed line itself; with STOCK_MODE=on its delivery warehouse is the "
        "one whose stock is read",
    )


class SupplyLine(Strict):
    po_line: PoLineRef
    supplier: str
    d_original: date
    qty: float
    open_qty: float


class StockAndSupplyOutput(ToolOutput):
    item: str
    stock: float | None = Field(
        description="free stock at as_of; null = unknown. With STOCK_MODE=on: what the engine "
        "gives to the demands (our estimate, after the clamp at 0 and the overdue needs)"
    )
    stock_known: bool
    stock_on_hand: float | None = Field(
        default=None, description="STOCK_MODE=on: the balance as read (may be negative)"
    )
    stock_overdue_qty: float | None = Field(
        default=None, description="STOCK_MODE=on: open demand overdue at as_of, served first"
    )
    stock_day: date | None = Field(default=None, description="STOCK_MODE=on: day of the balance")
    stock_note: str | None = Field(
        default=None,
        description="STOCK_MODE=on: ok / negative (counted as 0) / unknown_<why>; null = the "
        "engine does not read stock (STOCK_MODE=off)",
    )
    stock_overlap_qty: float | None = Field(
        default=None,
        description="STOCK_MODE=on: the partly received delayed line's quantity taken out of the "
        "stock (STOCK_OVERLAP=net)",
    )
    stock_basis: str | None = Field(
        default=None,
        description="STOCK_MODE=on: how the reading was made, comma-separated: backfilled (our "
        "estimate (backfilled), before the reconstructed anchor), po_line_item, "
        "delayed_line_netted, other_lines_dropped; null = read directly",
    )
    supply: tuple[SupplyLine, ...]


# ---- impact ------------------------------------------------------------------------------------
class ImpactInput(Strict):
    event_id: int
    mode: ArrivalMode = "announced"
    arrivals: tuple[ArrivalPart, ...] | None = Field(
        default=None,
        max_length=2,
        description="what-if: replace the announced arrival(s) with these (one or two parts)",
    )


class ImpactLink(Strict):
    """One demand of the event (`reference.schema.IMPACT_LINK_COLUMNS` minus truth)."""

    level: int
    need_item: str | None
    demand_source: DemandSource
    pa: str | None
    ps: str | None
    pn: str | None
    pr: str | None
    prod_code: str | None
    prod_item: str | None
    qty_needed: float | None
    need_date: date | None
    cover_base: date | None
    cover_new: date | None
    delay_days: int
    d_plan_start: date | None
    d_plan_end: date | None
    new_completion: date | None
    ca: str | None
    cn: str | None
    cr: str | None
    customer: str | None
    customer_due: date | None
    customer_link_source: CustomerLinkSource | None
    customer_slack: float | None = Field(
        description="customer margin in days: due - (new completion + t2_days); < 0 = late"
    )
    hit: bool
    confidence: Confidence | None
    t2_days: int = Field(
        default=0, description="T2 (production end -> shipment) subtracted from the margin"
    )
    t2_source: T2Source = Field(
        default="none", description="median / p80 of the family's T2, or none (T2 = 0)"
    )
    delay_working_days: int = Field(
        default=0, description="delay_days in Italian working days (planned -> new completion)"
    )
    slack_working_days: int | None = Field(
        default=None, description="customer margin in Italian working days; < 0 = late"
    )
    customer_line_value: float | None = Field(
        default=None, description="the linked customer line's value as exported (EUR, no FX)"
    )
    already_short: bool | None = Field(
        default=None,
        description="PAST_DUE_DEMAND=separate: true = needed before as_of, already short and not "
        "caused by this delay (never a hit); null with include / exclude",
    )
    need_date_earliest: date | None = Field(
        default=None,
        description="the need date by the order's earliest line (as_of-safe); = need_date_latest "
        "on a one-line order",
    )
    need_date_latest: date | None = Field(
        default=None, description="the need date by the order's latest line (the reference's)"
    )
    mrp_need_date: date | None = Field(
        default=None,
        description="the need date Cyberplan's latest move known by as_of implies (mrp_moves); "
        "null = no move. Cyberplan's number, never mixed into ours",
    )


class ImpactSummary(Strict):
    """The event row (`reference.schema.IMPACT_EVENT_COLUMNS`)."""

    item: str | None
    demands: int
    demands_hit: int
    prod_orders_hit: int
    customer_lines_hit: int
    customers_hit: int
    short_qty: float
    worst_slack: float | None
    earliest_due_hit: date | None
    max_delay_days: int
    proposal: Proposal
    reason: str
    partial_qty: float | None
    partial_by: date | None
    priority: float
    max_delay_working_days: int = Field(
        default=0, description="the largest link delay in Italian working days"
    )
    value_customers_late: float | None = Field(
        default=None,
        description="sum of the positive line values of the distinct customer lines that ship "
        "late (credit lines left out); null = a late line has no value",
    )
    value_po_delayed: float | None = Field(
        default=None, description="PO line value x delayed qty / ordered qty; null = unknown"
    )
    already_short_demands: int | None = Field(
        default=None,
        description="PAST_DUE_DEMAND=separate: demands needed before as_of, already short and not "
        "caused by this delay; never summed with the hit. Null with include / exclude",
    )
    already_short_qty: float | None = Field(
        default=None, description="their quantity (PAST_DUE_DEMAND=separate), null otherwise"
    )
    accept_until: date | None = Field(
        default=None,
        description="the latest arrival of the delayed quantity that hits no need on or after "
        "as_of (our estimate); null = no demand, or no arrival in the horizon hits one",
    )
    stock_qty: float | None = Field(
        default=None,
        description="stock on hand the engine gave to the demands (our estimate; after the "
        "clamp at 0 and the overdue needs); null = unknown or STOCK_MODE=off",
    )
    stock_on_hand: float | None = Field(
        default=None, description="the balance as read (may be negative); null = unknown"
    )
    stock_overdue_qty: float | None = Field(
        default=None, description="open demand overdue at as_of, served from the stock first"
    )
    stock_day: date | None = Field(default=None, description="the day of the stock balance")
    stock_note: str | None = Field(
        default=None,
        description="ok / negative (counted as 0) / unknown_<why>; null = STOCK_MODE=off",
    )
    stock_overlap_qty: float | None = Field(
        default=None,
        description="the partly received delayed line's quantity taken out of the stock "
        "(STOCK_OVERLAP=net); null = unknown or STOCK_MODE=off",
    )
    stock_basis: str | None = Field(
        default=None,
        description="how the reading was made, comma-separated: backfilled (our estimate "
        "(backfilled), before the reconstructed anchor), po_line_item, delayed_line_netted, "
        "other_lines_dropped; null = read directly",
    )
    uncertainty: str | None = Field(
        default=None,
        description="comma-separated uncertainty flags (need_date_uncertain, mrp_moved, "
        "stock_decisive, supply_uncertain, link_uncertain); null = none. An accept with a flag "
        "is shown 'no impact found - check'",
    )


class ImpactOutput(ToolOutput):
    event_id: int
    mode: ArrivalMode
    what_if: bool = Field(description="true when the arrivals were overridden")
    arrivals: tuple[ArrivalPart, ...]
    summary: ImpactSummary
    links: tuple[ImpactLink, ...]


# ---- propose_action ----------------------------------------------------------------------------
class ProposeActionInput(Strict):
    impact: ImpactOutput
    supply: StockAndSupplyOutput | None = None
    supplier: SupplierHistoryOutput | None = None


class ProposeActionOutput(ToolOutput):
    event_id: int
    action: Proposal
    urgency: Urgency
    reason: str
    partial_qty: float | None
    partial_by: date | None
    priority: float
    trace: tuple[str, ...] = Field(description="the rules that fired, in order (for 'why')")


# ---- draft_supplier_email ----------------------------------------------------------------------
class DraftSupplierEmailInput(Strict):
    proposal: ProposeActionOutput
    event: EventRecord
    language: Language = "it"
    impact: ImpactOutput | None = Field(
        default=None,
        description="the event's impact: the count of customer lines hit and our requested date",
    )


class DraftSupplierEmailOutput(ToolOutput):
    event_id: int
    drafted: bool = Field(description="false when no draft is allowed (see refused_reason)")
    refused_reason: str | None
    subject: str
    body: str
    source: Literal["llm", "template", "none"]
    fallback_reason: str | None
    draft_only: Literal[True] = True


# ---- log_decision ------------------------------------------------------------------------------
class LogDecisionInput(Strict):
    event_id: int
    event_key: str | None = Field(
        default=None, description="the event's stable key; looked up from event_id when absent"
    )
    po_line: PoLineRef | None = Field(
        default=None,
        description="the event's current PO line, stored with the decision; looked up from the "
        "event row when absent",
    )
    proposal: Proposal
    planner_action: PlannerAction
    reason: str = ""
    actor: str
    as_of: date


class LogDecisionOutput(ToolOutput):
    event_id: int
    event_key: str | None = None
    entry_id: int
    logged_at: datetime


# ---- the registry's error record -------------------------------------------------------------
class ToolErrorOutput(Strict):
    tool: str
    error: str
    message: str
