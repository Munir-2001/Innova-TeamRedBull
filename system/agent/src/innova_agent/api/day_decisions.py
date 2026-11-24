"""The latest planner decision on each item of the day, in one call (Supplier follow-up's tabs).

`GET /ui/day-decisions?as_of&mode` reads the append-only audit log, as the event's decision log
does (`GET /ui/events/{key}/decisions`): rows of that day only, keyed by the stable event key,
a row logged on another PO line than the item's current one does not count, and in demo mode the
rows before the latest demo reset are hidden. Read-only; only the planner action comes back,
never the reason or the actor. Out-of-scope items are not in the run, so not in the answer.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep, RunDep
from innova_agent.api.events_schemas import Out
from innova_agent.api.exports import latest_decisions
from innova_agent.config import Settings, get_settings

router = APIRouter(tags=["events"], dependencies=[Depends(require_internal_token)])


class DayDecision(Out):
    key: str
    event_key: str
    planner_action: str = Field(description="accept, edit or reject: the latest of the day")


class DayDecisionsResponse(Out):
    as_of: date
    items: tuple[DayDecision, ...] = Field(description="only the items with a decision")


@router.get("/ui/day-decisions", response_model=DayDecisionsResponse)
def day_decisions(
    run: RunDep,
    data: DataDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DayDecisionsResponse:
    items = list(run.items)
    try:
        latest = latest_decisions(session, run, items, data.synthetic or settings.demo_real_data)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return DayDecisionsResponse(
        as_of=run.as_of,
        items=tuple(
            DayDecision(key=i.key, event_key=i.event_key, planner_action=latest[i.event_key])
            for i in items
            if i.event_key in latest
        ),
    )
