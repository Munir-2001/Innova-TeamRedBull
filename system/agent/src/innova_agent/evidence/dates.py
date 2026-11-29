"""`evidence dates`: our predicted dates against the ERP's actual dates, strict (exact day).

The owner's rule (29 Nov 2026): an expected date of the 19th is right only when it happens on the
19th; any other day is an error, counted in days. So, unlike the 7-day lateness rule of `truth.py`,
the headline number here is the exact-match rate; the shares within 1 / 3 / 7 days are context.

For every announced delay event of the window, the daily run (`run_daily_triage`, the app's
engine settings) is replayed on the event's email day, and three predictions are compared:
- **PO line arrival**: the engine's arrival of the delayed line (announced date + ship days when
  the supplier gave a ship date, the later part of a partial split, never before the email day)
  vs `po_lines.d_received` (the last receipt)
- **production order**: the engine's `new_completion` (planned completion + the extra days the
  delay causes) vs `production_orders.d_completed`
- **customer line**: the date the engine's margin implies, `customer_due - customer_slack`
  (= new completion + T2 on a produced order; due + delay days + T2 on a BOM demand), vs
  `customer_lines.d_shipped`; and, as context, the UI's "expected" (the latest `new_completion` of
  the line's links)

Naive baselines on the same pairs: the supplier's date as written (arrival), the planned
completion (production) and the customer due (customer line).

**Hindsight.** Predictions come from the run alone (`EventPrediction` holds no actual date). The
actual dates (`Actuals`) are read from the package's end-state fields afterwards, for scoring only.

**Censoring.** A pair is not scored when its actual date is missing at the export (not yet
received / completed / shipped, or closed without it), or when the predicted date is within
`CENSOR_DAYS` of the export date or after it (it may not have happened yet, so only the early
outcomes would be seen). Both counts are reported.

Error = actual - predicted, in calendar days: > 0 means it happened later than we said.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from innova_agent.evidence.replay import NOT_A_CUSTOMER_LINK
from innova_agent.evidence.report import Stat
from innova_agent.evidence.stats import mean, quantile, share, wilson
from innova_agent.evidence.truth import LATE_TOLERANCE_DAYS, CustomerKey, customer_key
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools.models import ImpactLink
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE
from steps.shared.contract.reader import open_contract
from steps.shared.data.base import ChainData, PoLineKey, norm_key

CENSOR_DAYS = 30
WITHIN_DAYS = (0, 1, 3, 7)
SPECIFIC_DEMANDS = 20  # the reference backtest's "specific parts only" cut
ProdKey = tuple[str, str, str, str]


# ---- predictions (from the run only) -------------------------------------------------------------
@dataclass(frozen=True)
class ProdPrediction:
    key: ProdKey
    level: int
    plan_end: date | None
    new_completion: date | None
    delay_days: int


@dataclass(frozen=True)
class CustomerPrediction:
    key: CustomerKey
    due: date | None
    margin_date: date | None  # due - tightest customer_slack of the line's links
    ui_date: date | None  # latest new_completion of the line's links
    slack: float | None  # tightest
    late: bool  # a hit link with customer_slack < 0 (the engine's "customer late")
    demand_source: str
    # every link of the line is a demand already short at the email day (PAST_DUE_DEMAND=separate):
    # late whatever this delay does, so the engine does not judge it
    already_short: bool = False


@dataclass(frozen=True)
class EventPrediction:
    """One announced event as the daily run of its email day saw it. No actual date inside."""

    day: date
    event_id: int
    event_key: str
    po_key: PoLineKey
    date_kind: str
    split: bool
    announced: date  # the supplier's date as written (the later part on a split)
    arrival: date  # the engine's arrival
    clamped: bool  # the engine moved the arrival to the email day (announced in the past)
    demands: int
    customer_lines_hit: int
    proposal: str
    urgency: str
    production: tuple[ProdPrediction, ...] = field(default_factory=tuple)
    customers: tuple[CustomerPrediction, ...] = field(default_factory=tuple)

    @property
    def predicts_customers_late(self) -> bool:
        return self.customer_lines_hit > 0


def _prod_key(a: str | None, s: str | None, n: str | None, r: str | None) -> ProdKey:
    key: ProdKey = norm_key((a or "", s or "", n or "", r or ""))
    return key


def _customers(item: DayItem) -> tuple[CustomerPrediction, ...]:
    by_line: dict[CustomerKey, list[ImpactLink]] = {}
    for link in item.impact.links:
        if link.ca is None or link.customer_link_source in NOT_A_CUSTOMER_LINK:
            continue
        by_line.setdefault(customer_key(link.ca, link.cn, link.cr), []).append(link)
    out = []
    for key, links in sorted(by_line.items()):
        due = min((x.customer_due for x in links if x.customer_due), default=None)
        slacks = [x.customer_slack for x in links if x.customer_slack is not None]
        slack = min(slacks) if slacks else None
        margin = due - timedelta(days=int(slack)) if due is not None and slack is not None else None
        ui = max((x.new_completion for x in links if x.new_completion), default=None)
        late = any(x.hit and x.customer_slack is not None and x.customer_slack < 0 for x in links)
        sources = sorted({x.demand_source for x in links})
        short = all(bool(x.already_short) for x in links)
        out.append(CustomerPrediction(key, due, margin, ui, slack, late, "+".join(sources), short))
    return tuple(out)


def _production(item: DayItem) -> tuple[ProdPrediction, ...]:
    best: dict[ProdKey, ProdPrediction] = {}
    for link in item.impact.links:
        if link.demand_source != "as_built" or link.pn is None:
            continue
        key = _prod_key(link.pa, link.ps, link.pn, link.pr)
        pred = ProdPrediction(
            key, link.level, link.d_plan_end, link.new_completion, link.delay_days
        )
        # one order can need the item on several links: keep its latest new completion
        old = best.get(key)
        if old is None or (pred.new_completion or date.min) > (old.new_completion or date.min):
            best[key] = pred
    return tuple(best[k] for k in sorted(best))


def prediction_from_item(day: date, item: DayItem) -> EventPrediction:
    event = item.event
    parts = item.arrival.arrivals
    raw = parts[-1].on
    arrival = max(raw, day)  # OVERDUE_SUPPLY=at_as_of: the engine's arrival is never before as_of
    split = event.split_status == "split" and len(parts) > 1
    announced = (event.date_later or event.new_date) if split else event.new_date
    summary = item.impact.summary
    return EventPrediction(
        day=day,
        event_id=item.event_id,
        event_key=item.event_key,
        po_key=norm_key(event.po_line.key),
        date_kind=event.date_kind,
        split=split,
        announced=announced,
        arrival=arrival,
        clamped=raw < day,
        demands=summary.demands,
        customer_lines_hit=summary.customer_lines_hit,
        proposal=item.proposal.action,
        urgency=item.urgency,
        production=_production(item),
        customers=_customers(item),
    )


def event_days(data: ChainData, start: date, end: date) -> list[date]:
    """Every day (weekends included) in [start, min(end, export date)] with an announced event."""
    last = min(end, data.export_date)
    return sorted(
        {
            e["as_of"]
            for e in data.events()
            if start <= e["as_of"] <= last and int(e["event_id"]) < PREDICTED_EVENT_ID_BASE
        }
    )


def run_predictions(
    data: ChainData, days: Sequence[date], options: PipelineOptions | None = None
) -> list[EventPrediction]:
    """The announced items of each day's run (predicted lines are not delay events)."""
    base = options or PipelineOptions()
    opts = PipelineOptions(
        mode=base.mode,
        risk_scored_by=base.risk_scored_by,
        risk_selection=base.risk_selection,
        risk_top_k=base.risk_top_k,
        risk_p_min=base.risk_p_min,
        include_predicted=False,
        draft_language=base.draft_language,
    )
    out: list[EventPrediction] = []
    for day in days:
        run = run_daily_triage(data, day, opts)
        out += [prediction_from_item(day, i) for i in run.items if i.source == "announced"]
    return sorted(out, key=lambda p: (p.day, p.event_id))


# ---- actual dates (scoring only) -----------------------------------------------------------------
@dataclass(frozen=True)
class Actuals:
    """End-state dates of the package. **Scoring only: never fed to a run.**"""

    received: dict[PoLineKey, date | None]
    completed: dict[ProdKey, date | None]
    shipped: dict[CustomerKey, date | None]
    export_date: date


def _last_or_none(values: Iterable[date | None]) -> date | None:
    """Several export rows for one key: missing when any is missing, else the latest."""
    seen = list(values)
    if not seen or any(v is None for v in seen):
        return None
    return max(v for v in seen if v is not None)


def load_actuals(data_dir: Path) -> Actuals:
    package, con = open_contract(data_dir)
    try:
        po = con.execute("SELECT a, s, n, r, d_received FROM po_lines").fetchall()
        prod = con.execute("SELECT a, s, n, r, d_completed FROM production_orders").fetchall()
        cust = con.execute("SELECT a, n, r, d_shipped FROM customer_lines").fetchall()
    finally:
        con.close()
    received: dict[PoLineKey, list[date | None]] = {}
    for a, s, n, r, d in po:
        received.setdefault(_prod_key(a, s, n, r), []).append(d)
    completed: dict[ProdKey, list[date | None]] = {}
    for a, s, n, r, d in prod:
        completed.setdefault(_prod_key(a, s, n, r), []).append(d)
    shipped: dict[CustomerKey, list[date | None]] = {}
    for a, n, r, d in cust:
        shipped.setdefault(customer_key(a, n, r), []).append(d)
    return Actuals(
        received={k: _last_or_none(v) for k, v in received.items()},
        completed={k: _last_or_none(v) for k, v in completed.items()},
        shipped={k: _last_or_none(v) for k, v in shipped.items()},
        export_date=date.fromisoformat(str(package.manifest["export_date"])),
    )


# ---- pairs and scoring ---------------------------------------------------------------------------
Pair = tuple[date | None, date | None]  # (predicted, actual)


@dataclass(frozen=True)
class Scored:
    total: int
    no_prediction: int
    no_actual: int  # actual missing and the prediction before the censor cut
    near_export: int  # prediction within CENSOR_DAYS of the export date or after it
    errors: tuple[int, ...]  # actual - predicted, days, of the scored pairs


def censor_cut(export_date: date, days: int = CENSOR_DAYS) -> date:
    return export_date - timedelta(days=days)


def score_pairs(pairs: Iterable[Pair], export_date: date, days: int = CENSOR_DAYS) -> Scored:
    cut = censor_cut(export_date, days)
    total = no_pred = no_actual = near = 0
    errors: list[int] = []
    for predicted, actual in pairs:
        total += 1
        if predicted is None:
            no_pred += 1
        elif predicted > cut:
            near += 1
        elif actual is None:
            no_actual += 1
        else:
            errors.append((actual - predicted).days)
    return Scored(total, no_pred, no_actual, near, tuple(errors))


def error_stats(section: str, group: str, scored: Scored) -> list[Stat]:
    errs = [float(e) for e in scored.errors]
    absolute = [abs(e) for e in errs]
    n = len(errs)
    stats = [
        Stat(section, group, "pairs", scored.total),
        Stat(section, group, "censored: no prediction", scored.no_prediction),
        Stat(section, group, "censored: no actual date at export", scored.no_actual),
        Stat(
            section,
            group,
            f"censored: predicted within {CENSOR_DAYS} d of export",
            scored.near_export,
        ),
        Stat(section, group, "scored", n),
    ]
    exact = sum(e == 0 for e in errs)
    low, high = wilson(exact, n)
    stats.append(Stat(section, group, "exact match (error = 0)", share(exact, n), n, low, high))
    stats.append(
        Stat(section, group, "actual later than predicted", share(sum(e > 0 for e in errs), n), n)
    )
    stats.append(
        Stat(section, group, "actual earlier than predicted", share(sum(e < 0 for e in errs), n), n)
    )
    stats.append(Stat(section, group, "signed error mean", mean(errs), n))
    stats.append(Stat(section, group, "signed error median", quantile(errs, 0.5), n))
    for q in (0.1, 0.9):
        stats.append(Stat(section, group, f"signed error p{round(q * 100)}", quantile(errs, q), n))
    stats.append(Stat(section, group, "abs error mean", mean(absolute), n))
    for q in (0.5, 0.75, 0.9):
        stats.append(Stat(section, group, f"abs error p{round(q * 100)}", quantile(absolute, q), n))
    for d in WITHIN_DAYS[1:]:
        k = sum(a <= d for a in absolute)
        stats.append(Stat(section, group, f"within {d} d", share(k, n), n))
    return stats


# ---- the three comparisons -----------------------------------------------------------------------
def arrival_pairs(
    preds: Iterable[EventPrediction], actuals: Actuals, *, baseline: bool = False
) -> list[Pair]:
    return [(p.announced if baseline else p.arrival, actuals.received.get(p.po_key)) for p in preds]


def production_pairs(
    preds: Iterable[EventPrediction],
    actuals: Actuals,
    *,
    baseline: bool = False,
    hit_only: bool = False,
) -> list[Pair]:
    return [
        (o.plan_end if baseline else o.new_completion, actuals.completed.get(o.key))
        for p in preds
        for o in p.production
        if not hit_only or o.delay_days > 0
    ]


CustomerPick = Callable[[CustomerPrediction], date | None]
CUSTOMER_DATES: dict[str, CustomerPick] = {
    "margin date (our estimate)": lambda c: c.margin_date,
    "UI expected (latest new completion)": lambda c: c.ui_date,
    "baseline: customer due": lambda c: c.due,
}


def customer_pairs(
    preds: Iterable[EventPrediction],
    actuals: Actuals,
    pick: CustomerPick,
    keep: Callable[[CustomerPrediction], bool] = lambda c: True,
) -> list[Pair]:
    return [(pick(c), actuals.shipped.get(c.key)) for p in preds for c in p.customers if keep(c)]


# ---- event level (the reference backtest's table, on the replay) ---------------------------------
@dataclass(frozen=True)
class Confusion:
    tp: int
    fp: int
    fn: int
    tn: int

    @property
    def scored(self) -> int:
        return self.tp + self.fp + self.fn + self.tn


def truly_late_event(
    pred: EventPrediction, actuals: Actuals, *, judged_only: bool = False
) -> bool | None:
    """Any linked customer line shipped more than 7 days after its due; None when no linked line
    with a due has shipped (the event is not scored, as in the reference backtest).
    `judged_only` leaves out the lines that are only already-short demands."""
    seen = False
    for c in pred.customers:
        if judged_only and c.already_short:
            continue
        shipped = actuals.shipped.get(c.key)
        if c.due is None or shipped is None:
            continue
        seen = True
        if shipped > c.due + timedelta(days=LATE_TOLERANCE_DAYS):
            return True
    return False if seen else None


def confusion(
    preds: Iterable[EventPrediction], actuals: Actuals, *, judged_only: bool = False
) -> Confusion:
    tp = fp = fn = tn = 0
    for p in preds:
        truth = truly_late_event(p, actuals, judged_only=judged_only)
        if truth is None:
            continue
        said = p.predicts_customers_late
        tp += said and truth
        fp += said and not truth
        fn += (not said) and truth
        tn += (not said) and (not truth)
    return Confusion(tp, fp, fn, tn)


def confusion_stats(group: str, c: Confusion) -> list[Stat]:
    section = "event level: customers late (> 7 d) vs predicted customer_lines_hit > 0"
    p_low, p_high = wilson(c.tp, c.tp + c.fp)
    r_low, r_high = wilson(c.tp, c.tp + c.fn)
    return [
        Stat(section, group, "TP", c.tp),
        Stat(section, group, "FP", c.fp),
        Stat(section, group, "FN", c.fn),
        Stat(section, group, "TN", c.tn),
        Stat(section, group, "precision", share(c.tp, c.tp + c.fp), c.tp + c.fp, p_low, p_high),
        Stat(section, group, "recall", share(c.tp, c.tp + c.fn), c.tp + c.fn, r_low, r_high),
    ]


# ---- the report ----------------------------------------------------------------------------------
def dates_stats(
    preds: Sequence[EventPrediction], actuals: Actuals, window_events: int
) -> list[Stat]:
    ex = actuals.export_date
    stats = [
        Stat("run", "all", "announced events in window (package)", window_events),
        Stat("run", "all", "events replayed", len(preds)),
        Stat(
            "run",
            "all",
            "events with arrival moved to the email day",
            sum(p.clamped for p in preds),
        ),
        Stat("run", "all", "events on a partial split", sum(p.split for p in preds)),
        Stat("run", "all", "censor cut (days before export)", CENSOR_DAYS),
    ]
    stats += confusion_stats("all events", confusion(preds, actuals))
    stats += confusion_stats(
        "all events, truth without already-short lines",
        confusion(preds, actuals, judged_only=True),
    )
    specific = [p for p in preds if p.demands <= SPECIFIC_DEMANDS]
    stats += confusion_stats(
        f"specific parts (<= {SPECIFIC_DEMANDS} demands)", confusion(specific, actuals)
    )
    high = [p for p in preds if p.urgency == "High"]
    c_high = confusion(high, actuals)
    low, hi = wilson(c_high.tp, c_high.tp + c_high.fp)
    stats.append(
        Stat(
            "event level: customers late (> 7 d) vs predicted customer_lines_hit > 0",
            "High urgency",
            "precision",
            share(c_high.tp, c_high.tp + c_high.fp),
            c_high.tp + c_high.fp,
            low,
            hi,
        )
    )

    sec = "PO line arrival vs d_received"
    stats += error_stats(
        sec, "our arrival (engine)", score_pairs(arrival_pairs(preds, actuals), ex)
    )
    stats += error_stats(
        sec,
        "baseline: supplier date as written",
        score_pairs(arrival_pairs(preds, actuals, baseline=True), ex),
    )
    for kind in ("arrival", "ship", "unknown"):
        sub = [p for p in preds if p.date_kind == kind]
        if sub:
            stats += error_stats(
                sec, f"our arrival, date_kind={kind}", score_pairs(arrival_pairs(sub, actuals), ex)
            )

    sec = "production order completion vs d_completed"
    stats += error_stats(
        sec, "new completion, all linked orders", score_pairs(production_pairs(preds, actuals), ex)
    )
    stats += error_stats(
        sec,
        "new completion, orders hit",
        score_pairs(production_pairs(preds, actuals, hit_only=True), ex),
    )
    stats += error_stats(
        sec,
        "baseline: planned completion, all",
        score_pairs(production_pairs(preds, actuals, baseline=True), ex),
    )
    stats += error_stats(
        sec,
        "baseline: planned completion, orders hit",
        score_pairs(production_pairs(preds, actuals, baseline=True, hit_only=True), ex),
    )

    sec = "customer line vs d_shipped"
    for label, pick in CUSTOMER_DATES.items():
        stats += error_stats(
            sec, f"{label}, all linked lines", score_pairs(customer_pairs(preds, actuals, pick), ex)
        )
        stats += error_stats(
            sec,
            f"{label}, lines flagged late",
            score_pairs(customer_pairs(preds, actuals, pick, lambda c: c.late), ex),
        )
    return stats
