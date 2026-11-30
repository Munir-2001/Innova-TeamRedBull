"""Response and request shapes of the impact-events API (`api/events.py`, #11).

`EventCard` is one row of Today, cut from a `pipeline.models.DayItem`: accounts and codes only
(the contract has no names), never a truth column (`t_*`) and never an email text. Predicted
cards are **our estimate**; announced and predicted values are never mixed in one number.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from innova_agent.api.localize import EventText, Localized, event_text, reason_line
from innova_agent.pipeline.models import DayItem, PromiseMark, RunSummary, Source
from innova_agent.tools.models import (
    ArrivalMode,
    ImpactLink,
    PlannerAction,
    PoLineRef,
    Proposal,
    Urgency,
)
from steps.s03_po_line.groups import PlannerGroup
from steps.s09_proposal.uncertainty import parse_flags
from steps.s09_proposal.urgency import POOR_SUPPLIER_LATE_SHARE
from steps.shared.display import order_code

SourceFilter = Literal["all", "announced", "predicted"]
GroupFilter = Literal["all", "late", "confirmed", "open_question"]


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EventCard(Out):
    key: str
    source: Source
    event_id: int
    event_key: str = Field(description="stable across nights; the audit log's key")
    as_of: date
    po_line: PoLineRef
    order_code: str = Field(description="display only")
    item: str | None
    supplier: str = Field(description="supplier account")
    urgency: Urgency
    action: Proposal
    reason: str
    priority: float
    worst_slack: float | None
    customer_lines_hit: int
    customers_hit: int
    prod_orders_hit: int
    short_qty: float
    partial_qty: float | None
    partial_by: date | None
    link_by_hand: bool
    group: PlannerGroup = Field(description="late / confirmed / open_question")
    drafted: bool
    new_arrival: date | None = Field(description="the last arrival date of the delayed line")
    d_original: date | None
    delay_days: int | None
    p_late: float | None = Field(description="predicted only")
    expected_slip_days: float | None = Field(description="predicted only")
    top_reasons: tuple[str, ...] | None = Field(description="predicted only")
    estimated: bool = Field(description="true for predicted, or when the arrival was shifted")
    reason_line: Localized | None = Field(
        default=None,
        description="it/en one-line reason of the proposal (worst link; margin incl. T2); "
        "presentation only",
    )
    supplier_late_share: float | None = Field(
        default=None, description="share of the supplier's received lines > 7 days late"
    )
    supplier_p80_slip_days: float | None = Field(
        default=None, description="supplier's usual re-slip (p80 days)"
    )
    supplier_lines: int = Field(default=0, description="received lines behind the late share")
    supplier_poor: bool = Field(
        default=False, description="late share at or above the poor-supplier threshold"
    )
    uncertainty: tuple[str, ...] = Field(
        default=(),
        description="the engine's uncertainty flags (s09_proposal.uncertainty); an accept with "
        "one is shown 'no impact found - check'",
    )
    from_confirmation: bool = Field(
        default=False,
        description="a delay case made from a recorded confirmation with a later date",
    )
    promise: PromiseMark | None = Field(
        default=None, description="the PO line's recorded confirmed promise, if any"
    )

    @classmethod
    def of(cls, item: DayItem) -> "EventCard":
        summary, proposal, arrival = item.impact.summary, item.proposal, item.arrival
        predicted = item.predicted
        return cls(
            key=item.key,
            source=item.source,
            event_id=item.event_id,
            event_key=item.event_key,
            as_of=item.as_of,
            po_line=item.event.po_line,
            order_code=order_code(item.event.po_line),
            item=item.event.item,
            supplier=item.event.po_supplier,
            urgency=proposal.urgency,
            action=proposal.action,
            reason=proposal.reason,
            priority=proposal.priority,
            worst_slack=summary.worst_slack,
            customer_lines_hit=summary.customer_lines_hit,
            customers_hit=summary.customers_hit,
            prod_orders_hit=summary.prod_orders_hit,
            short_qty=summary.short_qty,
            partial_qty=proposal.partial_qty,
            partial_by=proposal.partial_by,
            link_by_hand=item.link_by_hand,
            group=item.group,
            drafted=item.draft is not None and item.draft.drafted,
            new_arrival=max((p.on for p in arrival.arrivals), default=None),
            d_original=arrival.d_original,
            delay_days=arrival.delay_days,
            p_late=predicted.p_late if predicted else None,
            expected_slip_days=predicted.expected_slip_days if predicted else None,
            top_reasons=predicted.top_reasons if predicted else None,
            estimated=item.source == "predicted" or arrival.estimated,
            reason_line=reason_line(item),
            supplier_late_share=item.supplier.late_share,
            supplier_p80_slip_days=item.supplier.p80_reslip_days,
            supplier_lines=item.supplier.n_lines,
            supplier_poor=item.supplier.late_share is not None
            and item.supplier.late_share >= POOR_SUPPLIER_LATE_SHARE,
            uncertainty=parse_flags(summary.uncertainty),
            from_confirmation=item.promise is not None and item.promise.case,
            promise=item.promise,
        )


DESCRIPTIONS = (
    "item code -> description (`reference/items.parquet`) of the codes in this response; empty "
    "without the item reference. Presentation only"
)


class EventDetail(DayItem):
    """The run's `DayItem`, unchanged, plus `text`: the display text of its English strings."""

    text: EventText = Field(
        description="reason, trace and top_reasons in it/en (presentation only; the machine "
        "fields are unchanged)"
    )
    item_descriptions: dict[str, str] = Field(default_factory=dict, description=DESCRIPTIONS)

    @classmethod
    def of(cls, item: DayItem, descriptions: dict[str, str] | None = None) -> "EventDetail":
        fields = {name: getattr(item, name) for name in DayItem.model_fields}
        return cls(**fields, text=event_text(item), item_descriptions=descriptions or {})


class ScopeInfo(Out):
    """Planner scoping of the caller (PLANNER_SCOPING=on, a scoped role): what limits the view."""

    suppliers: int = Field(description="supplier accounts assigned")
    buyer_codes: int = Field(description="buyer codes assigned (item_master.ar_codappr)")


class EventsResponse(Out):
    as_of: date
    mode: ArrivalMode
    summary: RunSummary = Field(
        description="counts of the items the caller may see, before the source, group and "
        "limit filters (`by_group`: items per planner group)"
    )
    items: tuple[EventCard, ...]
    scope: ScopeInfo | None = Field(
        default=None, description="null: every supplier; else the caller's assignment"
    )
    item_descriptions: dict[str, str] = Field(default_factory=dict, description=DESCRIPTIONS)


class LinksResponse(Out):
    as_of: date
    mode: ArrivalMode
    key: str
    event_id: int
    event_key: str
    items: tuple[ImpactLink, ...]
    total: int = 0  # links of the event before paging (`offset` / `limit`)
    customer_lines_total: int = Field(
        default=0, description="distinct customer lines (a, n, r) of all the event's links"
    )
    customer_lines_late: int = Field(
        default=0, description="of which late by the engine's rule (a hit link, margin < 0)"
    )
    item_descriptions: dict[str, str] = Field(default_factory=dict, description=DESCRIPTIONS)


class MrpProposal(Out):
    """One production order of the event: our estimate and the MRP's proposal, never mixed."""

    prod_code: str = Field(description="production order code, display only")
    prod_item: str | None
    new_completion: date | None = Field(
        description="our estimate: the latest new completion of the order's links"
    )
    mrp_due: date = Field(description="Cyberplan's proposed due date (latest move message)")
    mrp_start: date | None = Field(description="Cyberplan's proposed start date")
    mrp_qty: float | None
    mrp_exported_on: date = Field(description="day Cyberplan exported the message (<= as_of)")


class MrpResponse(Out):
    as_of: date
    key: str
    event_key: str
    orders: int = Field(description="production orders in the event's links")
    with_proposal: int = Field(description="of which with a Cyberplan move known at as_of")
    items: tuple[MrpProposal, ...] = Field(description="orders with a proposal, by code")


class DecisionRequest(Out):
    planner_action: PlannerAction
    event_key: str = Field(
        min_length=1,
        max_length=200,
        description="the item's `event_key` the planner saw; another key on the route now -> 409",
    )
    reason: str = Field(default="", max_length=500)
    actor: str = Field(min_length=1, max_length=100)


class DecisionResponse(Out):
    entry_id: int
    logged_at: datetime
    event_id: int
    event_key: str
    proposal: Proposal


class RiskMeta(Out):
    scored_by: str
    selection: str


class EmailText(Out):
    """The email's text (`email_bodies`), read-only; only with SHOW_EMAIL_TEXT=true."""

    key: str
    email_id: str
    body: str


class DayStatus(Out):
    as_of: date
    mode: ArrivalMode
    state: Literal["ready", "computing", "failed"] = Field(
        description="ready: the day's run is cached; computing: it runs in the background, ask "
        "again; failed: that run raised (said once), the day's own call gives the error"
    )


class LiveStatus(Out):
    """APP_MODE=live: how fresh the package is. Counts and table names only."""

    updated_at: datetime = Field(
        description="when the package was written (its manifest's generated_at, else the "
        "manifest file's time)"
    )
    age_workdays: int = Field(
        description="Italian working days from export_date to today (Rome); 0 = today's export"
    )
    stale_feeds: tuple[str, ...] = Field(
        default=(), description="feeds that end too long before export_date (table names only)"
    )
    stale: bool = Field(
        description="age_workdays > LIVE_STALE_WORKDAYS (the last update failed or did not run) "
        "or a stale feed"
    )


class EventsMeta(Out):
    export_date: date
    data_through: date | None = Field(
        default=None, description="latest order/receipt/completion/shipment date of the export"
    )
    last_complete_day: date = Field(description="the last day the package holds in full")
    last_day_with_items: date | None = Field(
        default=None,
        description="the last day on or before last_complete_day with at least one item "
        "(the default day of system/ui's Today); None when no day has one",
    )
    synthetic: bool
    show_email_text: bool = Field(
        default=False, description="SHOW_EMAIL_TEXT and an email_bodies table in the package"
    )
    demo_available: bool = Field(
        default=False, description="demo mode: synthetic package, or DEMO_REAL_DATA=true"
    )
    tables: tuple[str, ...]
    risk: RiskMeta
    sim_id: str | None = Field(
        default=None, description="simulation mode on (SIM_ROOT and SIM_ID): the simulation's id"
    )
    mode: Literal["replay", "live"] = Field(
        default="replay", description="APP_MODE: a replay on an export, or the live package"
    )
    live: LiveStatus | None = Field(default=None, description="APP_MODE=live only")


class DecisionEntry(Out):
    """One `decision_logged` row of the audit log (append-only)."""

    id: int
    at: datetime
    actor: str
    planner_action: str
    reason: str
    proposal: str
    sim_id: str | None = Field(
        default=None, description="the simulation the decision was recorded in; null = live"
    )


class DecisionsResponse(Out):
    as_of: date
    key: str
    event_id: int
    event_key: str
    items: tuple[DecisionEntry, ...] = Field(description="oldest first")
    stale_items: tuple[DecisionEntry, ...] = Field(
        default=(),
        description="oldest first: decisions under this item's key logged while it sat on another "
        "PO line (a re-link moved it since); not this item's decision",
    )
