"""Exports (#12): the Today list and the decision log as CSV or PDF, in Italian or English.

- `GET /ui/exports/today.{csv|pdf}?as_of&mode&source&urgency&lang`: the day's ranked items with the
  same filters as Today, and the latest planner decision on each (audit log, that day).
- `GET /ui/exports/decisions.{csv|pdf}?start&end&lang`: the decisions logged between two dates
  (Italian calendar days, both included; at most 366 days), oldest first.

Read-only (the package and the audit log), same internal token as every `/ui` endpoint. The files
may show supplier accounts and actors, as the app does; nothing about them is logged here.
"""

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep, RunDep
from innova_agent.api.events_schemas import SourceFilter
from innova_agent.demo import latest_reset_id
from innova_agent.exports.labels import ROME, Lang
from innova_agent.exports.render import to_csv, to_pdf
from innova_agent.exports.tables import Decision, Table, decisions_table, today_table
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.tools.context import DECISION_ACTION, DECISION_ENTITY
from innova_agent.tools.models import ArrivalMode, Urgency

router = APIRouter(tags=["exports"], dependencies=[Depends(require_internal_token)])

Format = Literal["csv", "pdf"]
MAX_RANGE_DAYS = 366
MAX_DECISIONS = 10_000
MEDIA: dict[Format, str] = {"csv": "text/csv; charset=utf-8", "pdf": "application/pdf"}
NAME: dict[str, dict[Lang, str]] = {
    "today": {"it": "oggi", "en": "today"},
    "decisions": {"it": "registro-decisioni", "en": "decision-log"},
}


def _file(table: Table, fmt: Format, lang: Lang, name: str) -> Response:
    content = to_csv(table, lang) if fmt == "csv" else to_pdf(table, lang)
    return Response(
        content=content,
        media_type=MEDIA[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{name}.{fmt}"',
            "Cache-Control": "no-store",
        },
    )


def _decision_rows(session: Session, day: date, ids: list[int]) -> Iterator[AuditLog]:
    if not ids:
        return iter(())
    return iter(
        session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == DECISION_ENTITY,
                AuditLog.action == DECISION_ACTION,
                AuditLog.entity_id.in_([str(i) for i in ids]),
                AuditLog.details["as_of"].astext == day.isoformat(),
            )
            .order_by(AuditLog.id)
        ).all()
    )


def latest_decisions(
    session: Session, run: DailyRun, items: list[DayItem], synthetic: bool
) -> dict[int, str]:
    """Event id -> the planner action of the latest decision on the item that day (hidden by a
    demo reset on the synthetic package, as in the event detail)."""
    out: dict[int, str] = {}
    hidden: dict[int, int] = {}
    for row in _decision_rows(session, run.as_of, [i.event_id for i in items]):
        event_id = int(row.entity_id)
        if synthetic:
            if event_id not in hidden:
                hidden[event_id] = latest_reset_id(session, event_id, run.as_of)
            if row.id <= hidden[event_id]:
                continue
        out[event_id] = str(row.details.get("planner_action", ""))
    return out


@router.get("/ui/exports/today.{fmt}")
def export_today(
    fmt: Format,
    run: RunDep,
    data: DataDep,
    session: SessionDep,
    mode: ArrivalMode = "announced",
    source: SourceFilter = "all",
    urgency: Annotated[list[Urgency] | None, Query()] = None,
    lang: Lang = "it",
) -> Response:
    items = [
        i
        for i in run.items
        if (source == "all" or i.source == source)
        and (not urgency or i.proposal.urgency in urgency)
    ]
    try:
        decisions = latest_decisions(session, run, items, data.synthetic)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    table = today_table(items, decisions, lang, run.as_of, mode, source)
    return _file(table, fmt, lang, f"{NAME['today'][lang]}-{run.as_of.isoformat()}")


def _rome_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=ROME)


def _parse_decision(row: AuditLog) -> Decision | None:
    if not row.entity_id.isdigit():
        return None
    details = row.details or {}
    return Decision(
        event_id=int(row.entity_id),
        as_of=str(details.get("as_of", "")),
        proposal=str(details.get("proposal", "")),
        planner_action=str(details.get("planner_action", "")),
        reason=str(details.get("reason", "")),
        actor=row.actor,
        at=row.at,
    )


@router.get("/ui/exports/decisions.{fmt}")
def export_decisions(
    fmt: Format,
    session: SessionDep,
    start: date,
    end: date,
    lang: Lang = "it",
) -> Response:
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start is after end")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "range longer than 366 days")
    try:
        rows = session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == DECISION_ENTITY,
                AuditLog.action == DECISION_ACTION,
                AuditLog.at >= _rome_midnight(start),
                AuditLog.at < _rome_midnight(end + timedelta(days=1)),
            )
            .order_by(AuditLog.id)
            .limit(MAX_DECISIONS)
        ).all()
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    decisions = [d for d in (_parse_decision(r) for r in rows) if d is not None]
    table = decisions_table(decisions, lang, start, end)
    name = f"{NAME['decisions'][lang]}-{start.isoformat()}-{end.isoformat()}"
    return _file(table, fmt, lang, name)
