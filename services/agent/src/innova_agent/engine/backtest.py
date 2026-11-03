"""Backtest the trigger engine day by day, as each day looked then (spec Phase 2, gate 2).

Every working day in [start, end]: open lines as of that day → trigger rules → guards, with a
simulated history of the follow-ups the engine itself raised (a follow-up stays open for
OPEN_WD working days or until the supplier writes or the line is received) plus Innova's real
chasers from the data. Outcomes use what happened later (receipt dates) only for scoring.
Aggregates only: no keys, accounts, names or email text leave this module.
"""

import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from innova_agent.engine import guards
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel.service import ReadService
from innova_agent.workdays import add_working_days, is_working_day, working_days_between

OPEN_WD = 5
LATE_DAYS = 7  # dictionary: late = received more than 7 days after the need date


@dataclass(frozen=True)
class BacktestResult:
    start: date
    end: date
    working_days: int
    follow_ups: int
    per_day: float
    by_trigger: dict[str, int] = field(default_factory=dict)
    lines_triggered: int = 0
    lines_later_late: int = 0
    late_triggered: int = 0
    recall_late: float = 0.0
    median_wd_before_need: float | None = None
    triggered_finished: int = 0
    triggered_on_time: int = 0
    noise_on_time: float = 0.0
    escalations: int = 0


@dataclass(frozen=True)
class _Open:
    key: str
    thread: str | None
    raised: date
    until: date


def _days(start: date, end: date) -> list[date]:
    out, day = [], start
    while day <= end:
        if is_working_day(day):
            out.append(day)
        day += timedelta(days=1)
    return out


def run_backtest(service: ReadService, start: date, end: date) -> BacktestResult:
    cfg = service.cfg
    opened: list[_Open] = []
    sent: list[tuple[str, date]] = []
    first_trigger: dict[str, date] = {}
    outcome: dict[str, tuple[date, date | None]] = {}  # key -> (need date, received)
    by_trigger: Counter[str] = Counter()
    escalations = 0
    days = _days(start, end)
    for day in days:
        views = service.open_views(day)
        by_key = {v.facts.key: v for v in views}
        for v in views:
            outcome.setdefault(v.facts.key, (v.facts.need_date, v.facts.d_received))
        # A simulated follow-up closes when its time is up, the line is received or the
        # supplier wrote on the line since it was raised.
        still: list[_Open] = []
        for o in opened:
            view = by_key.get(o.key)
            replied = view is not None and any(
                e.direction == "supplier_to_innova" and o.raised <= e.sent_on <= day
                for e in view.facts.emails
            )
            if day <= o.until and view is not None and not replied:
                still.append(o)
        opened = still
        found = [c for v in views if (c := fu.evaluate(v, cfg)) is not None]
        chasers = service.store.chasers(add_working_days(day, -guards.WEEK_WD), day)
        history = guards.History(
            open_keys=frozenset(o.key for o in opened),
            open_threads=frozenset(o.thread for o in opened if o.thread),
            sent=tuple(sent) + tuple((c["supplier"], c["sent_on"]) for c in chasers),
        )
        for c in guards.apply(found, history, cfg, day).kept:
            key = c.view.facts.key
            by_trigger[c.trigger] += 1
            escalations += c.stage == "escalate_to_planner"
            sent.append((c.view.facts.supplier, day))
            opened.append(_Open(key, c.thread_id, day, add_working_days(day, OPEN_WD)))
            first_trigger.setdefault(key, day)
    return _score(start, end, days, by_trigger, escalations, first_trigger, outcome)


def _score(
    start: date,
    end: date,
    days: list[date],
    by_trigger: Counter[str],
    escalations: int,
    first_trigger: dict[str, date],
    outcome: dict[str, tuple[date, date | None]],
) -> BacktestResult:
    need = {k: n for k, (n, _) in outcome.items()}
    received = {k: rec for k, (_, rec) in outcome.items() if rec is not None}
    late_keys = {k for k, rec in received.items() if (rec - need[k]).days > LATE_DAYS}
    late_triggered = {
        k for k in late_keys if k in first_trigger and first_trigger[k] <= received[k]
    }
    leads = [working_days_between(first_trigger[k], need[k]) for k in late_triggered]
    finished = {k for k in first_trigger if k in received}
    on_time = {k for k in finished if (received[k] - need[k]).days <= LATE_DAYS}
    total = sum(by_trigger.values())
    return BacktestResult(
        start=start,
        end=end,
        working_days=len(days),
        follow_ups=total,
        per_day=total / len(days) if days else 0.0,
        by_trigger=dict(by_trigger.most_common()),
        lines_triggered=len(first_trigger),
        lines_later_late=len(late_keys),
        late_triggered=len(late_triggered),
        recall_late=len(late_triggered) / len(late_keys) if late_keys else 0.0,
        median_wd_before_need=statistics.median(leads) if leads else None,
        triggered_finished=len(finished),
        triggered_on_time=len(on_time),
        noise_on_time=len(on_time) / len(finished) if finished else 0.0,
        escalations=escalations,
    )


def render_markdown(r: BacktestResult) -> str:
    """Aggregates only, for docs/backtest-2025.md."""
    lead = "—" if r.median_wd_before_need is None else f"{r.median_wd_before_need:+.0f} wd"
    triggers = "\n".join(f"| {t} | {n:,} |" for t, n in r.by_trigger.items()) or "| — | 0 |"
    return f"""# Backtest of the follow-up engine, {r.start} → {r.end}

Replayed day by day with the rules in `config/rules.json`. Each day sees only what was known
then; outcomes (receipt dates) are used for scoring only. Aggregates only.

| Measure | Value |
|---|---|
| Working days replayed | {r.working_days} |
| Follow-ups raised | {r.follow_ups:,} ({r.per_day:.1f} per working day, all planners together) |
| Escalations to planner (3rd no-reply) | {r.escalations:,} |
| Lines that got at least one follow-up | {r.lines_triggered:,} |
| Lines that were later received > 7 days after need | {r.lines_later_late:,} |
| … of which got a follow-up before receipt | {r.late_triggered:,} |
| **Recall** (later-late lines that got a follow-up) | **{r.recall_late:.1%}** |
| Median lead of the first follow-up before the need date (late lines) | {lead} |
| Triggered lines received so far | {r.triggered_finished:,} |
| … of which arrived on time (≤ 7 days after need) | {r.triggered_on_time:,} |
| **Noise** (triggered lines that ended on time) | **{r.noise_on_time:.1%}** |

## Follow-ups by trigger

| Trigger | Follow-ups |
|---|---|
{triggers}

Per planner-day cannot be computed yet: the export has no planner field (planner_assignment
is empty). Thresholds were not tuned to improve these numbers.
"""
