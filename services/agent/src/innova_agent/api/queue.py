"""Follow-up queue endpoints (internal token). The web forwards the signed-in user as `actor`."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from innova_agent import queue
from innova_agent.api import access
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.ui import AsOfDep, ServiceDep
from innova_agent.config import Settings, get_settings
from innova_agent.readmodel import schemas as s
from innova_agent.roles import Capability
from innova_agent.workdays import add_working_days

router = APIRouter(tags=["queue"], dependencies=[Depends(require_internal_token)])
APPROVE = Depends(access.require(Capability.APPROVE_DRAFTS))
SettingsDep = Annotated[Settings, Depends(get_settings)]
SENT_WINDOW_WD = 20


class Actor(BaseModel):
    actor: str = Field(min_length=1, max_length=100)


class RejectBody(Actor):
    reason: str = Field(min_length=1, max_length=500)


class EditBody(Actor):
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=10_000)


class BulkBody(Actor):
    ids: list[int] = Field(min_length=1, max_length=200)


class ActionResult(BaseModel):
    id: int
    status: str


def _guard[T](fn: Callable[[], T]) -> T:
    """Queue errors → 404 (unknown id) or 409 (action not allowed in this status)."""
    try:
        return fn()
    except queue.QueueError as exc:
        code = status.HTTP_404_NOT_FOUND if "no follow-up" in str(exc) else status.HTTP_409_CONFLICT
        raise HTTPException(code, str(exc)) from exc


@router.get("/queue", response_model=s.FollowUpsResponse)
def list_queue(
    session: SessionDep,
    service: ServiceDep,
    as_of: AsOfDep,
    status_: Annotated[Literal["to_approve", "sent"], Query(alias="status")] = "to_approve",
) -> s.FollowUpsResponse:
    if status_ == "sent":
        rows = queue.list_sent(session, add_working_days(as_of, -SENT_WINDOW_WD), as_of)
    else:
        rows = queue.list_open(session, as_of)
    return s.FollowUpsResponse(as_of=as_of, items=service.queued(rows, as_of))


@router.post("/queue/{fid}/approve", dependencies=[APPROVE], response_model=ActionResult)
def approve(fid: int, body: Actor, session: SessionDep, settings: SettingsDep) -> ActionResult:
    row = _guard(lambda: queue.approve(session, fid, actor=body.actor, outbox=settings.outbox_dir))
    session.commit()
    return ActionResult(id=row.id, status=row.status)


@router.post("/queue/approve", dependencies=[APPROVE], response_model=list[ActionResult])
def bulk_approve(body: BulkBody, session: SessionDep, settings: SettingsDep) -> list[ActionResult]:
    rows = _guard(
        lambda: queue.bulk_approve(session, body.ids, actor=body.actor, outbox=settings.outbox_dir)
    )
    session.commit()
    return [ActionResult(id=r.id, status=r.status) for r in rows]


@router.post("/queue/{fid}/reject", dependencies=[APPROVE], response_model=ActionResult)
def reject(fid: int, body: RejectBody, session: SessionDep) -> ActionResult:
    row = _guard(lambda: queue.reject(session, fid, actor=body.actor, reason=body.reason))
    session.commit()
    return ActionResult(id=row.id, status=row.status)


@router.post("/queue/{fid}/edit", dependencies=[APPROVE], response_model=ActionResult)
def edit(fid: int, body: EditBody, session: SessionDep) -> ActionResult:
    row = _guard(
        lambda: queue.edit(session, fid, actor=body.actor, subject=body.subject, body=body.body)
    )
    session.commit()
    return ActionResult(id=row.id, status=row.status)


@router.post("/queue/{fid}/undo", dependencies=[APPROVE], response_model=ActionResult)
def undo(fid: int, body: Actor, session: SessionDep) -> ActionResult:
    row = _guard(lambda: queue.undo(session, fid, actor=body.actor))
    session.commit()
    return ActionResult(id=row.id, status=row.status)
