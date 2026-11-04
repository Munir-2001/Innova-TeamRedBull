"""Pure, as_of-aware domain rules for PO lines. No I/O; every input is already filtered to
facts known on or before `as_of` (the store guarantees it, tests check both sides).

Rules follow `docs/reference/data-dictionary.md` §2/§4 and `docs/reference/spec.md` §2.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from innova_agent.readmodel.config import RulesConfig
from innova_agent.workdays import working_days_between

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
Direction = Literal["supplier_to_innova", "innova_to_supplier", "other"]

# Dictionary §4: events whose new_delivery_date is a supplier promise.
PROMISE_EVENTS = frozenset(
    {
        "order_confirmation",
        "new_delivery_date",
        "delay_notice",
        "shipping_notice",
        "arrival_notice",
        "partial_delivery",
        "anticipation",
    }
)
SHIPPING_EVENTS = frozenset({"shipping_notice", "arrival_notice"})
NEEDS_ANSWER_EVENTS = frozenset({"question_or_info", "partial_delivery", "anticipation"})
# Outbound mail that does not leave Innova waiting for the supplier.
NOT_WAITING_OUTBOUND = frozenset({"reply", "cancellation"})
PLAUSIBLE_BEFORE_ORDER = timedelta(days=60)
PLAUSIBLE_AFTER_ORDER = timedelta(days=730)


@dataclass(frozen=True)
class EmailFact:
    email_id: int
    thread_id: str
    sent_at: datetime
    sent_on: date
    direction: Direction
    event: str | None  # LLM event for supplier mail, rules event otherwise
    reason_category: str | None
    summary: str | None
    new_delivery_date: date | None
    affects_delivery: str | None
    link_confidence: str | None


@dataclass(frozen=True)
class LineFacts:
    a: str
    s: str
    n: str
    r: str
    order_code: str
    supplier: str
    supplier_group: str
    item: str
    qty: float
    price: float | None
    warehouse: str | None
    closed_flag: str
    d_order: date
    d_original: date
    d_due: date | None
    d_first_receipt: date | None
    d_received: date | None
    emails: tuple[EmailFact, ...] = ()  # only sent_on <= as_of, oldest first
    score: float | None = None  # p_late_order_time (0–1); None = no score
    prod_orders: int = 0
    customer_lines: int = 0
    earliest_customer_due: date | None = None
    supplier_late_rate: float | None = None
    supplier_received: int = 0

    @property
    def key(self) -> str:
        return f"{self.a}-{self.s}-{self.n}-{self.r}"

    @property
    def display(self) -> str:
        number = self.n.zfill(5) if self.n.isdigit() else self.n
        return f"{self.a[2:]}/{number}·{self.r}"

    @property
    def need_date(self) -> date:
        return self.d_original  # v1 proxy, data dictionary §2


# Fields named `date` shadow the type inside their class; annotate with this alias.
Day = date


@dataclass(frozen=True)
class PromisePoint:
    date: Day
    known_on: Day
    source: Literal["email", "erp"]
    email_id: int | None


@dataclass(frozen=True)
class CurrentPromise:
    date: Day | None
    source: Literal["email", "erp"] | None
    known_on: Day | None
    previous: Day | None


@dataclass(frozen=True)
class RiskReason:
    code: str
    text: str


@dataclass(frozen=True)
class LineView:
    """Everything the screens need about one line at one as_of."""

    facts: LineFacts
    as_of: date
    history: tuple[PromisePoint, ...]
    promise: CurrentPromise
    state: State
    need_wd: int
    gap_wd: int | None
    shipped_on: date | None
    received_on: date | None
    thread_state: ThreadState
    thread_since: date | None
    risk_score: int | None
    reasons: tuple[RiskReason, ...] = field(default_factory=tuple)


def is_open(facts: LineFacts, as_of: date) -> bool:
    """Dictionary §2: open at as_of (lines closed without receipt are excluded)."""
    if facts.d_order > as_of:
        return False
    if facts.d_received is not None:
        return facts.d_received > as_of
    return facts.closed_flag == "C"


def _plausible(facts: LineFacts, day: date) -> bool:
    return facts.d_order - PLAUSIBLE_BEFORE_ORDER <= day <= facts.d_order + PLAUSIBLE_AFTER_ORDER


def promise_history(facts: LineFacts, as_of: date, data_end: date) -> tuple[PromisePoint, ...]:
    """Supplier promises known by as_of: email notes (dictionary §4 rule), plus the ERP's
    end-state `d_due` only once as_of has reached the export date."""
    points: list[PromisePoint] = []
    for email in facts.emails:
        if (
            email.sent_on > as_of
            or email.direction != "supplier_to_innova"
            or email.event not in PROMISE_EVENTS
            or email.affects_delivery == "no"
            or email.new_delivery_date is None
            or not _plausible(facts, email.new_delivery_date)
        ):
            continue
        if points and points[-1].date == email.new_delivery_date:
            continue
        points.append(PromisePoint(email.new_delivery_date, email.sent_on, "email", email.email_id))
    erp_due = facts.d_due if as_of >= data_end and facts.d_due != facts.d_original else None
    if erp_due is not None and (not points or points[-1].date != erp_due):
        points.append(PromisePoint(erp_due, data_end, "erp", None))
    return tuple(points)


def current_promise(history: tuple[PromisePoint, ...]) -> CurrentPromise:
    if not history:
        return CurrentPromise(None, None, None, None)
    latest = history[-1]
    previous = history[-2].date if len(history) > 1 else None
    return CurrentPromise(latest.date, latest.source, latest.known_on, previous)


def shipped_on(facts: LineFacts, as_of: date) -> date | None:
    for email in facts.emails:
        if email.sent_on <= as_of and email.event in SHIPPING_EVENTS:
            return email.sent_on
    if facts.d_first_receipt is not None and facts.d_first_receipt <= as_of:
        return facts.d_first_receipt
    return None


def received_on(facts: LineFacts, as_of: date) -> date | None:
    return facts.d_received if facts.d_received and facts.d_received <= as_of else None


def is_cancelled(facts: LineFacts, as_of: date) -> bool:
    """Closed without receipt. The close date is unknown, so only trusted at the export."""
    return facts.closed_flag == "S" and facts.d_received is None and not is_open(facts, as_of)


def thread_state(
    facts: LineFacts, as_of: date, received: date | None
) -> tuple[ThreadState, date | None]:
    """Who is the line waiting on? A supplier question/proposal not yet followed by an
    Innova email -> waiting on Innova; an Innova email with no supplier reply since ->
    waiting on supplier."""
    if received is not None:
        return "closed", received
    last_innova: EmailFact | None = None
    open_question: EmailFact | None = None
    last_supplier: EmailFact | None = None
    for email in facts.emails:
        if email.sent_on > as_of:
            continue
        if email.direction == "innova_to_supplier":
            open_question = None
            if email.event not in NOT_WAITING_OUTBOUND:
                last_innova = email
        elif email.direction == "supplier_to_innova":
            last_supplier = email
            if email.event in NEEDS_ANSWER_EVENTS and open_question is None:
                open_question = email
    if open_question is not None:
        return "waiting_on_innova", open_question.sent_on
    if last_innova is not None and (
        last_supplier is None or last_supplier.sent_at < last_innova.sent_at
    ):
        return "waiting_on_supplier", last_innova.sent_on
    return "none", None


def compute_state(
    facts: LineFacts,
    as_of: date,
    promise: CurrentPromise,
    shipped: date | None,
    received: date | None,
    risk_score: int | None,
    cfg: RulesConfig,
) -> State:
    if received is not None:
        return "received"
    if is_cancelled(facts, as_of):
        return "cancelled"
    if shipped is not None:
        return "shipped"
    target = promise.date or facts.need_date
    if as_of > target:
        return "overdue"
    if promise.date is None:
        waited = working_days_between(facts.d_order, as_of)
        return "ordered" if waited < cfg.no_confirmation_wd else "awaiting_confirmation"
    if working_days_between(facts.need_date, promise.date) > 0:
        return "confirmed_late"
    slipped = promise.previous is not None and promise.date > promise.previous
    if slipped or (risk_score is not None and risk_score >= cfg.high_risk_score):
        return "at_risk"
    return "confirmed_on_time"


def _slips(history: tuple[PromisePoint, ...]) -> tuple[int, int]:
    """(number of times the promise moved later, total wd moved later)."""
    count = total = 0
    for before, after in zip(history, history[1:], strict=False):
        if after.date > before.date:
            count += 1
            total += working_days_between(before.date, after.date)
    return count, total


def risk_reasons(
    facts: LineFacts,
    as_of: date,
    view_state: State,
    history: tuple[PromisePoint, ...],
    promise: CurrentPromise,
    gap_wd: int | None,
    need_wd: int,
    risk_score: int | None,
    cfg: RulesConfig,
) -> tuple[RiskReason, ...]:
    """Explanations ordered by severity. Empty for received/cancelled lines."""
    if view_state in ("received", "cancelled"):
        return ()
    reasons: list[RiskReason] = []
    if view_state == "overdue":
        late_by = working_days_between(promise.date or facts.need_date, as_of)
        reasons.append(RiskReason("overdue", f"Overdue by {late_by} wd"))
    if gap_wd is not None and gap_wd > 0:
        reasons.append(RiskReason("promise_after_need", f"Promise {gap_wd} wd after need date"))
    moves, moved_wd = _slips(history)
    if moves:
        reasons.append(RiskReason("promise_slipped", f"Promise moved {moves}× (+{moved_wd} wd)"))
    waited = working_days_between(facts.d_order, as_of)
    if promise.date is None and waited >= cfg.no_confirmation_wd:
        reasons.append(RiskReason("no_confirmation", f"No confirmation after {waited} wd"))
    if view_state != "shipped" and 0 <= need_wd <= cfg.need_date_near_wd:
        reasons.append(
            RiskReason("need_date_near", f"Need date in {need_wd} wd, no shipping notice")
        )
    if risk_score is not None and risk_score >= cfg.at_risk_score:
        reasons.append(RiskReason("model_score", f"Model: {risk_score}% late risk at order time"))
    rate = facts.supplier_late_rate
    if (
        rate is not None
        and rate >= cfg.supplier_late_rate
        and facts.supplier_received >= cfg.supplier_min_lines
    ):
        reasons.append(
            RiskReason("supplier_history", f"Supplier late on {round(rate * 100)}% of lines")
        )
    return tuple(reasons)


def build_view(facts: LineFacts, as_of: date, data_end: date, cfg: RulesConfig) -> LineView:
    history = promise_history(facts, as_of, data_end)
    promise = current_promise(history)
    shipped = shipped_on(facts, as_of)
    received = received_on(facts, as_of)
    score = None if facts.score is None else round(facts.score * 100)
    state = compute_state(facts, as_of, promise, shipped, received, score, cfg)
    need_wd = working_days_between(as_of, facts.need_date)
    gap = None if promise.date is None else working_days_between(facts.need_date, promise.date)
    t_state, t_since = thread_state(facts, as_of, received)
    reasons = risk_reasons(facts, as_of, state, history, promise, gap, need_wd, score, cfg)
    return LineView(
        facts=facts,
        as_of=as_of,
        history=history,
        promise=promise,
        state=state,
        need_wd=need_wd,
        gap_wd=gap,
        shipped_on=shipped,
        received_on=received,
        thread_state=t_state,
        thread_since=t_since,
        risk_score=score,
        reasons=reasons,
    )


AT_RISK_STATES = frozenset({"confirmed_late", "at_risk", "overdue"})
UNCONFIRMED_STATES = frozenset({"ordered", "awaiting_confirmation"})


def is_at_risk(view: LineView, horizon_wd: int, cfg: RulesConfig) -> bool:
    """Contract `scope=at_risk`: open and (bad state, due soon and unconfirmed, or high score)."""
    if view.state in ("received", "cancelled", "shipped") or not is_open(view.facts, view.as_of):
        return False
    if view.state in AT_RISK_STATES:
        return True
    if view.state in UNCONFIRMED_STATES and view.need_wd <= horizon_wd:
        return True
    return view.risk_score is not None and view.risk_score >= cfg.at_risk_score
