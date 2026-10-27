"""Supplier scorecard metrics as of a date (spec §3 screen 6). Pure functions over line views
that already contain only facts known by as_of."""

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from innova_agent.readmodel.domain import EmailFact, LineView
from innova_agent.workdays import working_days_between

LATE_DAYS = 7
RELIABLE_DAYS = 7
NON_ASKING_OUTBOUND = frozenset({"cancellation", "reply"})


@dataclass(frozen=True)
class SupplierStats:
    received_lines: int
    late_rate: float | None
    median_reply_wd: float | None
    confirmation_lag_wd: float | None
    warning_lead_wd: float | None
    revised_promise_reliability: float | None


def _median(values: list[int]) -> float | None:
    return round(float(statistics.median(values)), 1) if values else None


def _share(hits: int, total: int) -> float | None:
    return round(hits / total, 3) if total else None


def is_late(view: LineView) -> bool:
    received = view.received_on
    return received is not None and (received - view.facts.d_original).days > LATE_DAYS


def reply_times(emails: list[EmailFact]) -> list[int]:
    """wd from an Innova email to the supplier's next email in the same thread."""
    by_thread: dict[str, list[EmailFact]] = defaultdict(list)
    for email in emails:
        by_thread[email.thread_id].append(email)
    waits = []
    for thread in by_thread.values():
        pending: EmailFact | None = None
        for email in sorted(thread, key=lambda e: e.sent_at):
            if email.direction == "innova_to_supplier" and email.event not in NON_ASKING_OUTBOUND:
                pending = pending or email
            elif email.direction == "supplier_to_innova" and pending is not None:
                waits.append(working_days_between(pending.sent_on, email.sent_on))
                pending = None
    return waits


def confirmation_lag(view: LineView) -> int | None:
    for email in view.facts.emails:
        if email.direction == "supplier_to_innova" and email.event == "order_confirmation":
            return working_days_between(view.facts.d_order, email.sent_on)
    return None


def warning_leads(view: LineView) -> list[int]:
    """For each delay notice: wd between the notice and the promise it replaced."""
    events = {e.email_id: e.event for e in view.facts.emails}
    leads = []
    for before, after in zip(view.history, view.history[1:], strict=False):
        if after.email_id is not None and events.get(after.email_id) == "delay_notice":
            leads.append(working_days_between(after.known_on, before.date))
    return leads


def revised_promise_met(view: LineView) -> bool | None:
    """None unless the line was received after at least one promise revision."""
    received = view.received_on
    if received is None:
        return None
    known = [p for p in view.history if p.known_on <= received]
    if len(known) < 2:
        return None
    return abs((received - known[-1].date).days) <= RELIABLE_DAYS


def compute(views: list[LineView]) -> dict[str, SupplierStats]:
    by_supplier: dict[str, list[LineView]] = defaultdict(list)
    for view in views:
        by_supplier[view.facts.supplier].append(view)
    result = {}
    for supplier, lines in by_supplier.items():
        received = [v for v in lines if v.received_on is not None]
        emails = list({e.email_id: e for v in lines for e in v.facts.emails}.values())
        lags = [lag for v in lines if (lag := confirmation_lag(v)) is not None]
        leads = [lead for v in lines for lead in warning_leads(v)]
        revised = [met for v in lines if (met := revised_promise_met(v)) is not None]
        result[supplier] = SupplierStats(
            received_lines=len(received),
            late_rate=_share(sum(is_late(v) for v in received), len(received)),
            median_reply_wd=_median(reply_times(emails)),
            confirmation_lag_wd=_median(lags),
            warning_lead_wd=_median(leads),
            revised_promise_reliability=_share(sum(revised), len(revised)),
        )
    return result


def weekly_trend(
    views: list[LineView], as_of: date, weeks: int
) -> list[tuple[date, float | None, int]]:
    """(week end, late share, received count) for the `weeks` weeks ending at as_of."""
    points = []
    for k in range(weeks - 1, -1, -1):
        end = date.fromordinal(as_of.toordinal() - 7 * k)
        start = date.fromordinal(end.toordinal() - 7)
        received = [v for v in views if v.received_on and start < v.received_on <= end]
        points.append(
            (end, _share(sum(is_late(v) for v in received), len(received)), len(received))
        )
    return points


def reason_counts(views: list[LineView]) -> list[tuple[str, int]]:
    seen: dict[int, str] = {}
    for view in views:
        for email in view.facts.emails:
            category = email.reason_category
            if email.direction == "supplier_to_innova" and category and category != "none_stated":
                seen[email.email_id] = category
    counts: dict[str, int] = defaultdict(int)
    for category in seen.values():
        counts[category] += 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
