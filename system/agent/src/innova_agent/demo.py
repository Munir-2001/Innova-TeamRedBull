"""Demo mode (#12): the curated demo cases and the append-only demo reset marker.

**Demo cases** are derived from the package, never hard-coded: the replay window is 2025, cut at
the package's export date and today. The *anchor* is the window's busiest day of announced
delay emails (ties: the earliest). The days are scanned in that order (at most
`MAX_SCAN_DAYS`), and each role takes the first matching item of the day's ranking that no
earlier role took. A role with no match is left out.

**Demo reset** never deletes or changes an audit row (the app's DB role may only SELECT/INSERT
on `audit_log`). It appends one marker row naming the demo cases (`event_key` + `as_of`; also
`event_id` for display); the decision log hides decisions on an item logged before the latest
marker that names it, and only in demo mode (a synthetic package, or a real one with
DEMO_REAL_DATA=true). Markers written before the stable key (16 Nov 2026, no `keyed_by`) name
the item by its bare `event_id` and are still read that way.

**Real data (DEMO_REAL_DATA=true, the silver Mac).** The same rules on a real package; the anchor
may be set with DEMO_ANCHOR_DAY. Case labels and logs carry counts and event keys only, never a
name.
"""

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun, DayItem
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE
from steps.shared.data.base import Row

WINDOW_START = date(2025, 1, 1)
WINDOW_END = date(2025, 12, 31)
MAX_SCAN_DAYS = 10

DEMO_ENTITY = "demo"
DEMO_RESET_ACTION = "demo_reset"
DEMO_RESET_ENTITY_ID = "synthetic"
KEYED_BY = "event_key"
"""`details.keyed_by` of a marker that names its cases by the stable event key."""

Role = Literal["announced", "predicted", "high_customer_impact", "accept"]
ROLE_ORDER: tuple[Role, ...] = ("announced", "predicted", "high_customer_impact", "accept")


class DemoError(LookupError):
    """No replay day in the window (the package ends before 2025 or starts after it)."""


@dataclass(frozen=True)
class DemoCase:
    role: Role
    label: str
    item: DayItem


@dataclass(frozen=True)
class DemoPlan:
    anchor: date
    window_start: date
    window_end: date
    cases: tuple[DemoCase, ...]

    @property
    def missing(self) -> tuple[Role, ...]:
        """The roles with no case on the scanned days (the panel says so)."""
        found = {c.role for c in self.cases}
        return tuple(r for r in ROLE_ORDER if r not in found)


def replay_window(export_date: date, today: date) -> tuple[date, date]:
    """The days a demo may replay: 2025, never after the export date nor today."""
    end = min(WINDOW_END, export_date, today)
    if end < WINDOW_START:
        raise DemoError("no replay day: the package ends before 2025")
    return WINDOW_START, end


def candidate_days(events: Iterable[Row], start: date, end: date) -> list[date]:
    """Days with announced delay emails in the window, busiest first (ties: earliest)."""
    counts = Counter(
        e["as_of"]
        for e in events
        if int(e["event_id"]) < PREDICTED_EVENT_ID_BASE and start <= e["as_of"] <= end
    )
    return sorted(counts, key=lambda d: (-counts[d], d))


# ---- roles -----------------------------------------------------------------------------------
def _announced(items: list[DayItem]) -> DayItem | None:
    return next(
        (
            i
            for i in items
            if i.source == "announced" and not i.link_by_hand and i.draft and i.draft.drafted
        ),
        None,
    )


def _predicted(items: list[DayItem]) -> DayItem | None:
    return next((i for i in items if i.source == "predicted"), None)


def _high_customer(items: list[DayItem]) -> DayItem | None:
    """The High item with the most customer lines late (ties: the day's ranking)."""
    hits = [i for i in items if i.urgency == "High" and i.impact.summary.customer_lines_hit > 0]
    return max(hits, key=lambda i: i.impact.summary.customer_lines_hit, default=None)


def _accept(items: list[DayItem]) -> DayItem | None:
    return next(
        (i for i in items if i.proposal.action == "accept" and i.impact.summary.demands_hit == 0),
        None,
    )


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def label(role: Role, item: DayItem) -> str:
    """One line: what the case shows."""
    if role == "announced":
        return "Announced by the supplier: the new date, its impact and a draft to check"
    if role == "predicted":
        return "Predicted late before any email (our estimate)"
    if role == "high_customer_impact":
        lines = _plural(item.impact.summary.customer_lines_hit, "customer line", "customer lines")
        return f"High: {lines} late"
    return "Accept: the delay hits no demand"


PICKS: dict[Role, Callable[[list[DayItem]], DayItem | None]] = {
    "announced": _announced,
    "predicted": _predicted,
    "high_customer_impact": _high_customer,
    "accept": _accept,
}


def pick_cases(days: list[date], run_of: Callable[[date], DailyRun]) -> tuple[DemoCase, ...]:
    """One case per role, scanning `days` in order (see the module doc)."""
    found: dict[Role, DemoCase] = {}
    used: set[tuple[date, str]] = set()
    for day in days[:MAX_SCAN_DAYS]:
        items = list(run_of(day).items)
        for role in ROLE_ORDER:
            if role in found:
                continue
            item = PICKS[role]([i for i in items if (i.as_of, i.key) not in used])
            if item is not None:
                used.add((item.as_of, item.key))
                found[role] = DemoCase(role, label(role, item), item)
        if len(found) == len(ROLE_ORDER):
            break
    return tuple(found[r] for r in ROLE_ORDER if r in found)


def plan(
    events: Iterable[Row],
    export_date: date,
    today: date,
    run_of: Callable[[date], DailyRun],
    anchor: date | None = None,
) -> DemoPlan:
    """The demo plan. `anchor` (DEMO_ANCHOR_DAY) is the first day, scanned first; it must be in
    the replay window. Without it the anchor is the busiest day (or the window's end)."""
    start, end = replay_window(export_date, today)
    days = candidate_days(events, start, end)
    if anchor is not None:
        if not start <= anchor <= end:
            raise DemoError("the demo anchor day is outside the replay window")
        days = [anchor, *(d for d in days if d != anchor)]
    first = days[0] if days else end
    return DemoPlan(first, start, end, pick_cases(days, run_of))


# ---- reset marker ----------------------------------------------------------------------------
def marker_cases(cases: Iterable[DemoCase]) -> list[dict[str, Any]]:
    return [
        {
            "key": c.item.key,
            "event_id": c.item.event_id,
            "event_key": c.item.event_key,
            "as_of": c.item.as_of.isoformat(),
        }
        for c in cases
    ]


def record_reset(session: Session, actor: str, demo: DemoPlan) -> AuditLog:
    """Append the marker row (flushed; the caller owns the transaction)."""
    return audit.record(
        session,
        actor=actor,
        action=DEMO_RESET_ACTION,
        entity_type=DEMO_ENTITY,
        entity_id=DEMO_RESET_ENTITY_ID,
        details={
            "anchor": demo.anchor.isoformat(),
            "keyed_by": KEYED_BY,
            "cases": marker_cases(demo.cases),
        },
    )


def latest_reset_id(session: Session, event_key: str, event_id: int, as_of: date) -> int:
    """Id of the latest reset marker naming this item of this day; 0 when none. A keyed marker
    names it by `event_key`; an older one by its bare `event_id` (the id of that night)."""
    day = as_of.isoformat()
    cases = AuditLog.details["cases"]
    found = session.scalar(
        select(func.max(AuditLog.id)).where(
            AuditLog.entity_type == DEMO_ENTITY,
            AuditLog.action == DEMO_RESET_ACTION,
            or_(
                cases.contains([{"event_key": event_key, "as_of": day}]),
                and_(
                    not_(AuditLog.details.has_key("keyed_by")),
                    cases.contains([{"event_id": event_id, "as_of": day}]),
                ),
            ),
        )
    )
    return int(found or 0)
