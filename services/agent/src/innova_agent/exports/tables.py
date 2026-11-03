"""The two exported tables, built from what the app already shows (read-only):

- Today: the day's ranked items (the pipeline's ranking, with the source filter), with the latest
  planner decision logged on each item that day;
- the decision log: the `decision_logged` rows of the audit log in a date range.

Rows hold display text in the export's language. Predicted items and estimated arrivals are
marked "nostra stima" / "our estimate".
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from innova_agent.exports.labels import (
    MODE_LABEL,
    Lang,
    day,
    moment,
    number,
    planner_action,
    signed_days,
    text,
    value,
)
from innova_agent.pipeline.models import PREDICTED_EVENT_ID_BASE, DayItem
from innova_agent.tools._common import order_code


@dataclass(frozen=True)
class Table:
    title: str
    subtitle: str
    note: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    widths: tuple[float, ...]  # relative column widths in the PDF


@dataclass(frozen=True)
class Decision:
    """One `decision_logged` audit row (entity id = the item's event id)."""

    event_id: int
    as_of: str
    proposal: str
    planner_action: str
    reason: str
    actor: str
    at: datetime


TODAY_COLUMNS = (
    "rank",
    "source",
    "urgency",
    "po_line",
    "item",
    "supplier",
    "delay",
    "customer_lines",
    "worst_margin",
    "proposal",
    "priority",
    "decision",
)
TODAY_WIDTHS = (4, 9, 6, 11, 9, 8, 15, 7, 9, 10, 6, 8)
DECISION_COLUMNS = ("event_key", "as_of", "proposal", "planner_action", "reason", "actor", "time")
DECISION_WIDTHS = (12, 8, 11, 8, 30, 16, 11)


def _source(item: DayItem, lang: Lang) -> str:
    label = value(item.source, lang)
    return f"{label} — {text('estimate', lang)}" if item.source == "predicted" else label


def _delay(item: DayItem, lang: Lang) -> str:
    """Announced: the delay and the arrival; predicted (or shifted): the arrival, our estimate."""
    arrival = max((p.on for p in item.arrival.arrivals), default=None)
    if item.source == "predicted":
        return f"{day(arrival)} ({text('estimate', lang)})" if arrival else ""
    delay = item.arrival.delay_days
    parts = [signed_days(delay, lang)] if delay is not None else []
    if arrival is not None:
        parts.append(f"({day(arrival)})")
    if item.arrival.estimated:
        parts.append(f"— {text('estimate', lang)}")
    return " ".join(parts)


def _margin(item: DayItem, lang: Lang) -> str:
    worst = item.impact.summary.worst_slack
    return text("no_customer_late", lang) if worst is None else signed_days(worst, lang)


def today_table(
    items: Sequence[DayItem],
    decisions: dict[int, str],
    lang: Lang,
    as_of: date,
    mode: str,
    source: str,
) -> Table:
    """`items` in the run's ranking (already filtered); `decisions`: event id -> planner action."""
    rows = tuple(
        (
            str(rank),
            _source(item, lang),
            value(item.proposal.urgency, lang),
            order_code(item.event.po_line),
            item.event.item or "",
            item.event.po_supplier,
            _delay(item, lang),
            str(item.impact.summary.customer_lines_hit),
            _margin(item, lang),
            value(item.proposal.action, lang),
            number(item.proposal.priority, lang, digits=2, fixed=True),
            planner_action(decisions[item.event_id], lang) if item.event_id in decisions else "",
        )
        for rank, item in enumerate(items, start=1)
    )
    return Table(
        title=text("today_title", lang, day=day(as_of)),
        subtitle=text(
            "today_filters",
            lang,
            mode=MODE_LABEL.get(mode, {}).get(lang, mode),
            source=value(source, lang),
            n=len(rows),
        ),
        note=text("today_note", lang),
        headers=tuple(text(c, lang) for c in TODAY_COLUMNS),
        rows=rows,
        widths=TODAY_WIDTHS,
    )


def event_key(event_id: int, lang: Lang) -> str:
    """`announced-<id>` / `predicted-<id> · our estimate` (predicted ids start at 1,000,000)."""
    if event_id >= PREDICTED_EVENT_ID_BASE:
        return f"predicted-{event_id} · {text('estimate', lang)}"
    return f"announced-{event_id}"


def decisions_table(decisions: Iterable[Decision], lang: Lang, start: date, end: date) -> Table:
    rows = tuple(
        (
            event_key(d.event_id, lang),
            day(date.fromisoformat(d.as_of)) if d.as_of else "",
            value(d.proposal, lang),
            planner_action(d.planner_action, lang),
            d.reason,
            d.actor,
            moment(d.at),
        )
        for d in decisions
    )
    return Table(
        title=text("decisions_title", lang),
        subtitle=text("decisions_range", lang, start=day(start), end=day(end), n=len(rows)),
        note=text("decisions_note", lang),
        headers=tuple(text(c, lang) for c in DECISION_COLUMNS),
        rows=rows,
        widths=DECISION_WIDTHS,
    )


# Supplier KPIs: the Suppliers screen's columns, account and group only (never a name).
SUPPLIER_COLUMNS = (
    ("account", "supplier"),
    ("group", "supplier_group"),
    ("open_lines", "open_lines"),
    ("at_risk", "at_risk"),
    ("received_lines", "received_lines"),
    ("late_rate", "late_rate"),
    ("median_reply_wd", "median_reply_wd"),
    ("confirmation_lag_wd", "confirmation_lag_wd"),
    ("warning_lead_wd", "warning_lead_wd"),
    ("revised_promise_reliability", "revised_promise_reliability"),
    ("customer_deliveries_affected", "customer_deliveries_affected"),
)
SUPPLIER_WIDTHS = (1.2, 0.8, 0.8, 0.8, 0.8, 0.8, 1.0, 1.0, 1.0, 1.2, 1.2)


def _kpi(raw: object, lang: Lang) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return str(raw)
    return number(float(raw), lang, digits=4)


def suppliers_table(rows: Iterable[dict[str, object]], lang: Lang, as_of: date) -> Table:
    """Supplier KPI rows (`SupplierRow` dumps) with headers and numbers in `lang`."""
    body = tuple(tuple(_kpi(r.get(field), lang) for field, _ in SUPPLIER_COLUMNS) for r in rows)
    return Table(
        title=text("suppliers_title", lang, day=day(as_of)),
        subtitle="",
        note="",
        headers=tuple(text(label, lang) for _, label in SUPPLIER_COLUMNS),
        rows=body,
        widths=SUPPLIER_WIDTHS,
    )
