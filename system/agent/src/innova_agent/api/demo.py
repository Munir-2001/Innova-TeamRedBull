"""Demo mode API (#12): the curated demo cases and the demo reset, on the live package.

`GET /ui/demo-cases` derives the cases from the day runs (`innova_agent.demo`), cached per
opened package. `POST /ui/demo/reset` appends one marker row to the audit log (never a delete);
the decision log then hides the demo cases' earlier decisions. Both refuse the live package
(409) unless `DEMO_REAL_DATA=true` (env only); the test fixtures always allow them.
Logs: counts and event keys only.
"""

import logging
import threading
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import demo
from innova_agent.api import access
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep, ScopeDep, day_run
from innova_agent.api.events_schemas import Out
from innova_agent.api.localize import Localized, demo_label_text
from innova_agent.config import Settings, get_settings
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun, Source
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.roles import Capability
from innova_agent.scoping import Scope, scoped_run
from innova_agent.tools.context import (
    DECISION_ACTION,
    DECISION_ENTITY,
    decision_entity_ids,
    po_line_changed,
)
from innova_agent.tools.models import Proposal, Urgency
from steps.shared.data.contract_data import ContractData
from steps.shared.workdays import today_in_rome

log = logging.getLogger(__name__)
router = APIRouter(tags=["demo"], dependencies=[Depends(require_internal_token)])

NOT_SYNTHETIC = "demo mode is only for the synthetic package (DEMO_REAL_DATA is off)"

_lock = threading.Lock()
_cache: dict[tuple[str, Scope | None], tuple[ContractData, demo.DemoPlan]] = {}
MAX_PLANS = 16


class DemoCaseOut(Out):
    role: demo.Role
    label: str = Field(description="one line: what the case shows")
    label_text: Localized = Field(description="`label` in it/en (presentation only)")
    key: str
    event_id: int
    event_key: str
    as_of: date
    source: Source
    urgency: Urgency
    action: Proposal
    customer_lines_hit: int


class DemoCasesResponse(Out):
    anchor: date = Field(description="the default replay day of the demo")
    window_start: date
    window_end: date
    cases: tuple[DemoCaseOut, ...]
    missing: tuple[demo.Role, ...] = Field(
        default=(), description="roles with no case on the scanned days (the panel says so)"
    )
    real_data: bool = Field(default=False, description="the package is not synthetic")


class DemoResetRequest(Out):
    actor: str = Field(min_length=1, max_length=100)


class DemoResetResponse(Out):
    entry_id: int
    logged_at: datetime
    anchor: date
    keys: tuple[str, ...] = Field(description="the demo cases whose decisions are hidden")
    hidden: int = Field(description="decisions logged on them before this reset")


def demo_allowed(data: ContractData, settings: Settings) -> bool:
    """Demo mode: a synthetic package, or a real one with DEMO_REAL_DATA=true."""
    return data.synthetic or settings.demo_real_data


def synthetic_data(
    data: DataDep, settings: Annotated[Settings, Depends(get_settings)]
) -> ContractData:
    if not demo_allowed(data, settings):
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_SYNTHETIC)
    return data


SyntheticDep = Annotated[ContractData, Depends(synthetic_data)]


def demo_plan(data: ContractData, settings: Settings, scope: Scope | None = None) -> demo.DemoPlan:
    """The package's demo plan, computed once per opened package, day and planner scope (a
    scoped buyer's cases come from their own suppliers' items)."""
    today = today_in_rome()
    key = (today.isoformat(), scope)
    options = PipelineOptions.from_settings(settings)

    def run_of(day: date) -> DailyRun:
        return scoped_run(day_run(data, day, options, settings), scope)

    with _lock:
        cached = _cache.get(key)
        if cached is not None and cached[0] is data:
            return cached[1]
        try:
            found = demo.plan(
                data.events(), data.export_date, today, run_of, settings.demo_anchor_day
            )
        except demo.DemoError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        if any(d is not data for d, _ in _cache.values()) or len(_cache) >= MAX_PLANS:
            _cache.clear()
        _cache[key] = (data, found)
        log.info(
            "demo plan",
            extra={
                "real_data": not data.synthetic,
                "anchor": found.anchor.isoformat(),
                "cases": len(found.cases),
                "keys": [c.item.key for c in found.cases],
                "missing": list(found.missing),
            },
        )
        return found


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _out(case: demo.DemoCase) -> DemoCaseOut:
    item = case.item
    return DemoCaseOut(
        role=case.role,
        label=case.label,
        label_text=demo_label_text(case.role, item.impact.summary.customer_lines_hit),
        key=item.key,
        event_id=item.event_id,
        event_key=item.event_key,
        as_of=item.as_of,
        source=item.source,
        urgency=item.urgency,
        action=item.proposal.action,
        customer_lines_hit=item.impact.summary.customer_lines_hit,
    )


@router.get("/ui/demo-cases", response_model=DemoCasesResponse)
def demo_cases(
    data: SyntheticDep, settings: Annotated[Settings, Depends(get_settings)], scope: ScopeDep
) -> DemoCasesResponse:
    found = demo_plan(data, settings, scope)
    return DemoCasesResponse(
        anchor=found.anchor,
        window_start=found.window_start,
        window_end=found.window_end,
        cases=tuple(_out(c) for c in found.cases),
        missing=found.missing,
        real_data=not data.synthetic,
    )


def _shown_decisions(session: SessionDep, case: demo.DemoCase) -> int:
    """Decisions on the case's item of its day that the decision log shows now (not those
    logged on another PO line, which the log lists as stale)."""
    item = case.item
    details = session.scalars(
        select(AuditLog.details).where(
            AuditLog.entity_type == DECISION_ENTITY,
            AuditLog.action == DECISION_ACTION,
            AuditLog.entity_id.in_(decision_entity_ids(item.event_key, item.event_id)),
            AuditLog.details["as_of"].astext == item.as_of.isoformat(),
            AuditLog.id > demo.latest_reset_id(session, item.event_key, item.event_id, item.as_of),
        )
    ).all()
    current = item.event.po_line.key
    return sum(1 for d in details if not po_line_changed(d, current))


@router.post(
    "/ui/demo/reset",
    response_model=DemoResetResponse,
    dependencies=[Depends(access.require(Capability.RESET_DEMO))],
)
def demo_reset(
    body: DemoResetRequest,
    data: SyntheticDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    scope: ScopeDep,
) -> DemoResetResponse:
    """Hide the demo cases' decisions with one appended marker row (nothing deleted)."""
    found = demo_plan(data, settings, scope)
    try:
        hidden = sum(_shown_decisions(session, c) for c in found.cases)  # before the marker
        row = demo.record_reset(session, body.actor, found)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return DemoResetResponse(
        entry_id=row.id,
        logged_at=row.at,
        anchor=found.anchor,
        keys=tuple(c.item.key for c in found.cases),
        hidden=hidden,
    )
