"""Response models for the UI read API. Field names, nullability and enums mirror
`docs/ui-api-contract.md` exactly; the web app parses them with matching zod schemas."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

State = Literal[
    "ordered",
    "awaiting_confirmation",
    "confirmed_on_time",
    "confirmed_late",
    "at_risk",
    "overdue",
    "shipped",
    "received",
    "cancelled",
]
ThreadState = Literal["waiting_on_supplier", "waiting_on_innova", "closed", "none"]
Confidence = Literal["high", "medium", "low"]
RiskReasonCode = Literal[
    "promise_after_need",
    "promise_slipped",
    "no_confirmation",
    "overdue",
    "need_date_near",
    "supplier_history",
    "model_score",
]
Trigger = Literal[
    "no_confirmation",
    "promise_after_need",
    "no_reply",
    "need_date_near",
    "high_risk_confirmed",
    "overdue_no_news",
]
Direction = Literal["supplier_to_innova", "innova_to_supplier"]


class SupplierRef(BaseModel):
    account: str
    name: str | None
    group: str


class ItemRef(BaseModel):
    code: str
    description: str | None


# Fields named `date` shadow the type inside their class; annotate with this alias.
Day = date


class PromiseOut(BaseModel):
    date: Day | None
    source: Literal["email", "erp"] | None
    known_on: Day | None
    previous: Day | None


class RiskReasonOut(BaseModel):
    code: RiskReasonCode
    text: str


class Risk(BaseModel):
    score: int | None
    reasons: list[RiskReasonOut]


class Downstream(BaseModel):
    prod_orders: int
    customer_lines: int
    earliest_customer_due: date | None = None  # earliest due of the customer lines affected


class LastEmail(BaseModel):
    email_id: int
    sent_at: datetime
    direction: Direction
    summary: str | None


class Thread(BaseModel):
    state: ThreadState
    since: date | None


class LineRow(BaseModel):
    key: str
    display: str
    a: str
    s: str
    n: str
    r: str
    order_code: str
    supplier: SupplierRef
    item: ItemRef
    qty: float
    d_order: date
    need_date: date
    need_wd: int
    promise: PromiseOut
    gap_wd: int | None
    state: State
    risk: Risk
    downstream: Downstream
    last_email: LastEmail | None
    thread: Thread


class LineLite(BaseModel):
    key: str
    display: str
    supplier: SupplierRef
    item: ItemRef
    qty: float
    need_date: date
    state: State


class ThreadEmail(BaseModel):
    email_id: int
    sent_at: datetime
    direction: str
    summary: str | None


class Facts(BaseModel):
    po: str
    line: str
    item: str
    qty: float
    need_date: date
    last_promise: date | None


class FollowUp(BaseModel):
    id: str
    status: Literal["to_approve", "sent"]
    trigger: Trigger
    trigger_label: str
    line: LineLite
    language: Literal["it", "en"]
    subject: str
    body: str
    facts: Facts
    created_on: date
    thread: list[ThreadEmail]
    stage: Literal["first", "reminder_1", "reminder_2", "escalate_to_planner"] = "first"
    priority: float = 0.0  # risk × impact × urgency (engine/priority.py)


class PromisePointOut(BaseModel):
    date: Day
    known_on: Day
    source: Literal["erp", "email"]
    email_id: int | None


class TimelineEntry(BaseModel):
    id: str
    at: datetime
    kind: Literal["erp", "email_in", "email_out"]
    event: str
    title: str
    summary: str | None
    confidence: Confidence | None
    email_id: int | None


class ProdOrderOut(BaseModel):
    prod_order: str
    product: str
    d_needed: date
    prod_due: date | None


class CustomerLineOut(BaseModel):
    customer_line: str
    customer: str
    d_requested: date | None
    d_confirmed: date | None


class DownstreamDetail(BaseModel):
    prod_orders: list[ProdOrderOut]
    customer_lines: list[CustomerLineOut]


class LineDetail(LineRow):
    warehouse: str | None
    price: float | None
    received_on: date | None
    promises: list[PromisePointOut]
    timeline: list[TimelineEntry]
    downstream_detail: DownstreamDetail
    followups: list[FollowUp]


class LinesResponse(BaseModel):
    as_of: date
    total: int
    items: list[LineRow]


class Kpi(BaseModel):
    value: int
    delta: int
    series: list[int]


class Kpis(BaseModel):
    to_approve: Kpi
    waiting_on_supplier: Kpi
    waiting_on_us: Kpi
    at_risk: Kpi


class Greeting(BaseModel):
    weekday: str
    date: str


class WaitingLine(LineRow):
    waiting_wd: int


class TodayResponse(BaseModel):
    as_of: date
    greeting: Greeting
    kpis: Kpis
    suppliers_waiting_on_us: int
    approve_now: list[FollowUp]
    at_risk_week: list[LineRow]
    waiting_on_supplier: list[WaitingLine]


class FollowUpsResponse(BaseModel):
    as_of: date
    items: list[FollowUp]


class InboxEmail(BaseModel):
    email_id: int
    sent_at: datetime
    event_type: str
    summary: str | None


class SuggestedReply(BaseModel):
    language: Literal["it", "en"]
    body: str


class InboxItem(BaseModel):
    line: LineLite
    thread_id: str
    since: date
    age_wd: int
    emails: list[InboxEmail]
    suggested_reply: SuggestedReply


class InboxResponse(BaseModel):
    as_of: date
    items: list[InboxItem]


class SupplierRow(SupplierRef):
    open_lines: int
    at_risk: int
    received_lines: int
    late_rate: float | None
    median_reply_wd: float | None
    confirmation_lag_wd: float | None
    warning_lead_wd: float | None
    revised_promise_reliability: float | None
    customer_deliveries_affected: int = 0  # customer lines waiting on its at-risk PO lines


class SuppliersResponse(BaseModel):
    as_of: date
    items: list[SupplierRow]


class TrendPoint(BaseModel):
    week: date
    late_rate: float | None
    received: int


class ReasonCount(BaseModel):
    category: str
    count: int


class SupplierDetail(SupplierRow):
    trend: list[TrendPoint]
    reasons: list[ReasonCount]
    open_line_items: list[LineRow]


class EmailDetail(BaseModel):
    email_id: int
    sent_at: datetime
    direction: str
    subject: str
    body: str
    sender_tag: str


class SearchResponse(BaseModel):
    lines: list[LineLite]
    suppliers: list[SupplierRef]
    items: list[ItemRef]


class CountsResponse(BaseModel):
    """Sidebar badges. Equal to `/today`'s to_approve and waiting_on_us KPI values."""

    as_of: date
    followups: int
    inbox: int


class MetaResponse(BaseModel):
    today: date
    data_start: date
    data_end: date
    synthetic: bool
    need_date_source: Literal["d_original"]
    demo_real_data: bool = False  # DEMO_REAL_DATA=true: the UI shows "Dati reali"


class Thresholds(BaseModel):
    no_confirmation_wd: int
    no_reply_wd: int
    need_date_near_wd: int
    overdue_no_news_days: int
    high_risk_score: int
    max_per_supplier_week: int


class UserOut(BaseModel):
    id: int
    email: str
    display_name: str
    role: str
    is_active: bool


class SettingsOverview(BaseModel):
    thresholds: Thresholds
    preview_last_week: dict[Trigger, int]
    do_not_chase: list[SupplierRef]
    holidays: list[date]
    users: list[UserOut]


class CustomerDelivery(BaseModel):
    """A customer line that depends on at least one PO line at risk (impact v1, reverse view)."""

    customer_line: str
    customer: SupplierRef  # account only; names come from an optional reference file
    due: date | None  # confirmed date, else requested
    product: str
    lines_at_risk: int
    worst_state: State
    worst_gap_wd: int | None
    lines: list[LineLite]  # the at-risk PO lines behind it, most severe first (max 5)


class CustomerDeliveriesResponse(BaseModel):
    as_of: date
    total: int
    items: list[CustomerDelivery]


class PlannerOut(BaseModel):
    id: int
    name: str


class PlannersResponse(BaseModel):
    items: list[PlannerOut]
