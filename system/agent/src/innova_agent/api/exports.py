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

from innova_agent.api import access
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep, RunDep, ScopeDep, day_run
from innova_agent.api.events_schemas import SourceFilter
from innova_agent.config import Settings, get_settings
from innova_agent.demo import latest_reset_id
from innova_agent.exports.labels import ROME, Lang
from innova_agent.exports.render import to_csv, to_pdf
from innova_agent.exports.tables import Decision, Table, decisions_table, today_table
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.roles import Capability
from innova_agent.scoping import Scope, scoped_run
from innova_agent.tools.context import (
    DECISION_ACTION,
    DECISION_ENTITY,
    decision_entity_ids,
    is_legacy_entity_id,
    po_line_changed,
)
from innova_agent.tools.models import ArrivalMode, Urgency
from steps.shared.data.contract_data import ContractData

router = APIRouter(
    tags=["exports"],
    dependencies=[Depends(require_internal_token), Depends(access.require(Capability.EXPORT))],
)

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


def _decision_rows(session: Session, day: date, ids: list[str]) -> Iterator[AuditLog]:
    if not ids:
        return iter(())
    return iter(
        session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == DECISION_ENTITY,
                AuditLog.action == DECISION_ACTION,
                AuditLog.entity_id.in_(ids),
                AuditLog.details["as_of"].astext == day.isoformat(),
            )
            .order_by(AuditLog.id)
        ).all()
    )


def latest_decisions(
    session: Session, run: DailyRun, items: list[DayItem], synthetic: bool
) -> dict[str, str]:
    """Event key -> the planner action of the latest decision on the item that day (rows keyed
    by the stable key or, logged before it, by the bare event id; hidden by a demo reset on the
    synthetic package, as in the event detail). A row logged on another PO line than the item's
    current one (a re-link moved it) does not count: the item is not decided."""
    owner = {
        entity: item
        for item in items
        for entity in decision_entity_ids(item.event_key, item.event_id)
    }
    out: dict[str, str] = {}
    hidden: dict[str, int] = {}
    for row in _decision_rows(session, run.as_of, list(owner)):
        item = owner[row.entity_id]
        if po_line_changed(row.details, item.event.po_line.key):
            continue
        if synthetic:
            if item.event_key not in hidden:
                hidden[item.event_key] = latest_reset_id(
                    session, item.event_key, item.event_id, run.as_of
                )
            if row.id <= hidden[item.event_key]:
                continue
        out[item.event_key] = str(row.details.get("planner_action", ""))
    return out


@router.get("/ui/exports/today.{fmt}")
def export_today(
    fmt: Format,
    run: RunDep,
    data: DataDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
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
        demo_mode = data.synthetic or settings.demo_real_data
        decisions = latest_decisions(session, run, items, demo_mode)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    table = today_table(items, decisions, lang, run.as_of, mode, source)
    return _file(table, fmt, lang, f"{NAME['today'][lang]}-{run.as_of.isoformat()}")


def _rome_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=ROME)


def _parse_decision(row: AuditLog) -> Decision | None:
    """A decision row keyed by the stable event key, or by the bare event id (before 16 Nov
    2026); None for a row that names neither."""
    details = row.details or {}
    if is_legacy_entity_id(row.entity_id):
        event_id, key = int(row.entity_id), None
    elif isinstance(details.get("event_id"), int) and details.get("event_key") == row.entity_id:
        event_id, key = int(details["event_id"]), row.entity_id
    else:
        return None
    return Decision(
        event_id=event_id,
        event_key=key,
        as_of=str(details.get("as_of", "")),
        proposal=str(details.get("proposal", "")),
        planner_action=str(details.get("planner_action", "")),
        reason=str(details.get("reason", "")),
        actor=row.actor,
        at=row.at,
    )


def in_scope(
    decisions: list[Decision], data: ContractData, settings: Settings, scope: Scope | None
) -> list[Decision]:
    """The decisions on items the caller may see: per day, the keys (and, for older rows, the
    bare ids) of that day's scoped run (predicted keys are ranks of the day's list, so the day
    matters). No scope: all of them."""
    if scope is None:
        return decisions
    options = PipelineOptions.from_settings(settings)
    allowed: dict[str, set[str]] = {}
    for day in sorted({d.as_of for d in decisions}):
        try:
            as_of = date.fromisoformat(day)
        except ValueError:
            allowed[day] = set()
            continue
        if as_of > data.export_date:
            allowed[day] = set()
            continue
        run = scoped_run(day_run(data, as_of, options, settings), scope)
        allowed[day] = {e for i in run.items for e in decision_entity_ids(i.event_key, i.event_id)}
    return [d for d in decisions if d.entity_id in allowed[d.as_of]]


@router.get("/ui/exports/decisions.{fmt}")
def export_decisions(
    fmt: Format,
    session: SessionDep,
    data: DataDep,
    scope: ScopeDep,
    settings: Annotated[Settings, Depends(get_settings)],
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
    parsed = [d for d in (_parse_decision(r) for r in rows) if d is not None]
    decisions = in_scope(parsed, data, settings, scope)
    table = decisions_table(decisions, lang, start, end)
    name = f"{NAME['decisions'][lang]}-{start.isoformat()}-{end.isoformat()}"
    return _file(table, fmt, lang, name)
