"""`evidence replay`: the daily pipeline replayed over working days, scored with hindsight.

For every working day (Mon–Fri) in [from, to] and on or before the export date (every
`step_days`-th one), `run_daily_triage(data, day, options)` runs on one `ContractData`. Each item
becomes an `Alert` (only engine outputs known at the day). The truth (`truth.py`) is joined
afterwards, for scoring only.

Definitions (docs/reference/evidence-sims.md):
- an announced alert is *real* when any of its linked customer lines is truly late; a predicted
  alert is *real* when its PO line is truly late
- a truly-late customer line (due within the window) is *caught* by a source when an alert of
  that source lists it with `customer_slack < 0` on a day before its due
- *warning days* = due − the first day it was caught
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from innova_agent.evidence.report import Stat
from innova_agent.evidence.stats import mean, quantile, share, wilson
from innova_agent.evidence.truth import CustomerKey, Truth, customer_key
from innova_agent.pipeline.models import DailyRun, DayItem, Source
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from steps.shared.data.base import ChainData, PoLineKey, norm_key

SOURCES: tuple[Source, ...] = ("announced", "predicted")
GROUPS = (*SOURCES, "all")
NOT_A_CUSTOMER_LINK = frozenset({"already_shipped", "none"})
WEEKEND = 5  # date.weekday() >= 5


@dataclass(frozen=True)
class Alert:
    """One item of one day's run, reduced to what scoring needs (no truth inside)."""

    day: date
    source: Source
    urgency: str
    review_unit: str  # announced: the event; predicted: the PO line within its scoring week
    po_key: PoLineKey
    action: str
    customers: frozenset[CustomerKey]  # linked customer lines (engine links, not shipped)
    flagged: tuple[tuple[CustomerKey, date], ...]  # (line, due) with customer_slack < 0


@dataclass(frozen=True)
class ReplayResult:
    days: tuple[date, ...]
    alerts: tuple[Alert, ...]


def working_days(start: date, end: date, export_date: date, step_days: int = 1) -> list[date]:
    """Mon–Fri in [start, min(end, export_date)], every `step_days`-th one."""
    if step_days < 1:
        raise ValueError("step_days must be >= 1")
    last = min(end, export_date)
    days, day = [], start
    while day <= last:
        if day.weekday() < WEEKEND:
            days.append(day)
        day += timedelta(days=1)
    return days[::step_days]


def _review_unit(item: DayItem) -> str:
    if item.source == "announced":
        return f"announced-{item.event_key}"
    scored = item.predicted.as_of.isoformat() if item.predicted else ""
    a, s, n, r = norm_key(item.event.po_line.key)
    return f"predicted-{a}|{s}|{n}|{r}|{scored}"


def alert_from_item(day: date, item: DayItem) -> Alert:
    customers: set[CustomerKey] = set()
    flagged: list[tuple[CustomerKey, date]] = []
    for link in item.impact.links:
        if link.ca is None or link.customer_link_source in NOT_A_CUSTOMER_LINK:
            continue
        key = customer_key(link.ca, link.cn, link.cr)
        customers.add(key)
        if link.customer_slack is not None and link.customer_slack < 0 and link.customer_due:
            flagged.append((key, link.customer_due))
    return Alert(
        day=day,
        source=item.source,
        urgency=item.urgency,
        review_unit=_review_unit(item),
        po_key=norm_key(item.event.po_line.key),
        action=item.proposal.action,
        customers=frozenset(customers),
        flagged=tuple(sorted(set(flagged))),
    )


def alerts_from_run(run: DailyRun) -> list[Alert]:
    return [alert_from_item(run.as_of, item) for item in run.items]


def run_replay(data: ChainData, days: Sequence[date], options: PipelineOptions) -> ReplayResult:
    alerts: list[Alert] = []
    for day in days:
        alerts += alerts_from_run(run_daily_triage(data, day, options))
    return ReplayResult(days=tuple(days), alerts=tuple(alerts))


# ---- pure scoring --------------------------------------------------------------------------------
def is_real(alert: Alert, truth: Truth) -> bool:
    if alert.source == "announced":
        return bool(alert.customers & truth.customer_late)
    return alert.po_key in truth.po_late


def _of(alerts: Iterable[Alert], group: str) -> list[Alert]:
    return [a for a in alerts if group == "all" or a.source == group]


def alerts_per_day(days: Sequence[date], alerts: Sequence[Alert], group: str) -> list[int]:
    counts = dict.fromkeys(days, 0)
    for a in _of(alerts, group):
        counts[a.day] = counts.get(a.day, 0) + 1
    return [counts[d] for d in days]


def precision(alerts: Sequence[Alert], truth: Truth) -> tuple[int, int]:
    """(real alerts, alerts)."""
    return sum(is_real(a, truth) for a in alerts), len(alerts)


def first_caught(alerts: Iterable[Alert], late: frozenset[CustomerKey]) -> dict[CustomerKey, date]:
    """Truly-late line -> the first day an alert flagged it before its due."""
    first: dict[CustomerKey, date] = {}
    for a in alerts:
        for key, due in a.flagged:
            if key in late and a.day < due and (key not in first or a.day < first[key]):
                first[key] = a.day
    return first


def warning_days(caught: dict[CustomerKey, date], truth: Truth) -> list[int]:
    return [(truth.customer_due[k] - day).days for k, day in caught.items()]


@dataclass(frozen=True)
class CaughtSplit:
    total: int
    announced_only: int
    predicted_only: int
    both: int
    neither: int

    @property
    def caught(self) -> int:
        return self.announced_only + self.predicted_only + self.both


def caught_split(alerts: Sequence[Alert], universe: frozenset[CustomerKey]) -> CaughtSplit:
    by_announced = set(first_caught(_of(alerts, "announced"), universe))
    by_predicted = set(first_caught(_of(alerts, "predicted"), universe))
    return CaughtSplit(
        total=len(universe),
        announced_only=len(by_announced - by_predicted),
        predicted_only=len(by_predicted - by_announced),
        both=len(by_announced & by_predicted),
        neither=len(universe - by_announced - by_predicted),
    )


def window_universe(result: ReplayResult, truth: Truth) -> frozenset[CustomerKey]:
    """Truly-late customer lines with due within the replayed window."""
    if not result.days:
        return frozenset()
    return truth.late_customers_due_within(result.days[0], result.days[-1])


# ---- stats ---------------------------------------------------------------------------------------
def _rate(section: str, group: str, metric: str, k: int, n: int) -> Stat:
    low, high = wilson(k, n)
    return Stat(section, group, metric, share(k, n), n, low, high)


def _quantiles(
    section: str, group: str, values: Sequence[float], qs: Sequence[float]
) -> list[Stat]:
    return [
        Stat(section, group, f"p{round(q * 100)}", quantile(values, q), len(values)) for q in qs
    ]


def replay_stats(result: ReplayResult, truth: Truth) -> list[Stat]:
    universe = window_universe(result, truth)
    stats: list[Stat] = [Stat("run", "all", "days replayed", len(result.days))]
    for group in GROUPS:
        alerts = _of(result.alerts, group)
        per_day = [float(c) for c in alerts_per_day(result.days, alerts, group)]
        stats.append(Stat("alerts per day", group, "mean", mean(per_day), len(per_day)))
        stats += _quantiles("alerts per day", group, per_day, (0.5, 0.9))
        stats.append(Stat("alerts per day", group, "max", max(per_day, default=None)))
        stats.append(_rate("precision", group, "all alerts", *precision(alerts, truth)))
        high = [a for a in alerts if a.urgency == "High"]
        stats.append(_rate("precision", group, "High alerts", *precision(high, truth)))
        warn = [float(w) for w in warning_days(first_caught(alerts, universe), truth)]
        stats += _quantiles("warning days", group, warn, (0.25, 0.5, 0.75))
    split = caught_split(result.alerts, universe)
    section = "truly-late customer lines"
    for metric in ("announced_only", "predicted_only", "both", "neither"):
        group, k = metric.replace("_", " "), getattr(split, metric)
        stats.append(Stat(section, group, "lines", k, split.total))
        stats.append(_rate(section, group, "share", k, split.total))
    stats.append(Stat("truly-late customer lines", "all", "lines (due in window)", split.total))
    return stats
