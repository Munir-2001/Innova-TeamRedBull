"""Simulation mode API (#51, #54): the configured simulation's range, status and per-day counts,
and its clock (the simulated day).

`GET /ui/sim` and `GET /ui/sim/clock` answer `{"enabled": false}` while SIM_ROOT or SIM_ID is
empty. The simulation folder is only read (`innova_agent.sim_mode`); `POST /ui/sim/clock`
appends one `sim_clock_set` audit row (never an update or a delete) and is for admin and
mrp_controller only (a legacy controller is the same stored role). Counts only: no id, code or
text of an email or an order.
"""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import roles, sim_mode
from innova_agent.api.access import UserDep
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep
from innova_agent.api.events_schemas import Out
from innova_agent.config import Settings, get_settings
from innova_agent.models import Role

router = APIRouter(tags=["sim"], dependencies=[Depends(require_internal_token)])

CLOCK_ROLES = frozenset({Role.ADMIN, Role.MRP_CONTROLLER})


class SimDayOut(Out):
    day: date
    emails: int
    events: int
    announced: int
    predicted: int
    high: int
    medium: int
    low: int
    link_by_hand: int


class SimInfo(Out):
    enabled: bool
    sim_id: str | None = None
    start: date | None = Field(default=None, description="first simulated day")
    end: date | None = Field(default=None, description="last simulated day")
    status: str | None = Field(default=None, description="sim.json status: running / done")
    source: str | None = Field(default=None, description="export / store")
    days_total: int | None = Field(default=None, description="calendar days of the range")
    days_done: int | None = Field(default=None, description="day files written so far")
    days: tuple[SimDayOut, ...] | None = None


class SimClockOut(Out):
    enabled: bool
    sim_id: str | None = None
    start: date | None = None
    end: date | None = None
    day: date | None = Field(default=None, description="the simulated day")
    entry_id: int | None = Field(default=None, description="its audit row; none = first day")
    set_at: datetime | None = None


class SimClockRequest(Out):
    day: date
    actor: str = Field(min_length=1, max_length=100)


def _sim(settings: Settings, *, with_days: bool) -> sim_mode.SimFolder:
    try:
        return sim_mode.read_sim(settings, with_days=with_days)
    except sim_mode.SimUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


def _clock_out(sim: sim_mode.SimFolder, clock: sim_mode.Clock) -> SimClockOut:
    return SimClockOut(
        enabled=True,
        sim_id=sim.sim_id,
        start=sim.start,
        end=sim.end,
        day=clock.day,
        entry_id=clock.entry_id,
        set_at=clock.set_at,
    )


def require_clock_role(user: UserDep) -> None:
    """403 unless the caller is admin or mrp_controller; internal tools (no user header) pass,
    as with `access.require`."""
    if user is not None and roles.stored_role(user.role) not in CLOCK_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "needs admin or mrp_controller")


@router.get("/ui/sim", response_model=SimInfo, response_model_exclude_none=True)
def sim_info(settings: Annotated[Settings, Depends(get_settings)]) -> SimInfo:
    if sim_mode.active_sim_id(settings) is None:
        return SimInfo(enabled=False)
    sim = _sim(settings, with_days=True)
    return SimInfo(
        enabled=True,
        sim_id=sim.sim_id,
        start=sim.start,
        end=sim.end,
        status=sim.status,
        source=sim.source,
        days_total=sim.days_total,
        days_done=len(sim.days),
        days=tuple(SimDayOut(**vars(d)) for d in sim.days),
    )


@router.get("/ui/sim/clock", response_model=SimClockOut, response_model_exclude_none=True)
def sim_clock(
    settings: Annotated[Settings, Depends(get_settings)], session: SessionDep
) -> SimClockOut:
    if sim_mode.active_sim_id(settings) is None:
        return SimClockOut(enabled=False)
    sim = _sim(settings, with_days=False)
    try:
        clock = sim_mode.latest_clock(session, sim)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    except sim_mode.SimUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return _clock_out(sim, clock)


@router.post(
    "/ui/sim/clock",
    response_model=SimClockOut,
    response_model_exclude_none=True,
    dependencies=[Depends(require_clock_role)],
)
def set_sim_clock(
    body: SimClockRequest,
    data: DataDep,
    settings: Annotated[Settings, Depends(get_settings)],
    session: SessionDep,
) -> SimClockOut:
    """Move the simulated day: one appended `sim_clock_set` row (latest wins)."""
    if sim_mode.active_sim_id(settings) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "simulation mode is off")
    sim = _sim(settings, with_days=False)
    if not sim.contains(body.day):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "the day is outside the simulation's range"
        )
    if body.day > data.export_date:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "the day is after the data export date"
        )
    try:
        row = sim_mode.record_clock(session, body.actor, sim, body.day)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return _clock_out(sim, sim_mode.Clock(day=body.day, entry_id=row.id, set_at=row.at))
