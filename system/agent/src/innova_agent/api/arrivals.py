"""`GET /ui/arrivals?as_of`: the delay and confirmation emails the mail listener processed, with
the listener's arrival time, so the UI can mark Today's and the Confirmations list's rows that
arrived since the planner last looked (docs/reference/mail-listener.md §2.7).

Reads the listener's published read model (`LISTENER_ROOT/published/arrivals.parquet`), never
its DuckDB file. Only emails sent on or before `as_of` (Rome date). An item names our own email
id (a hash, no address), the kind, the arrival time and counts: no code, text or name. Without
`LISTENER_ROOT` the answer is an empty list with `available: false`.
"""

from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status

from innova_agent.api.deps import require_internal_token
from innova_agent.api.events_schemas import Out
from innova_agent.api.ui import as_of_param
from innova_agent.config import Settings, get_settings
from innova_agent.listener.overlay import listener_root
from steps.s01_email_in.listener_store import read_published

router = APIRouter(tags=["listener"], dependencies=[Depends(require_internal_token)])


class Arrival(Out):
    email_id: str
    kind: Literal["delay", "confirmation"]
    received_at: datetime
    sent_date: date | None
    n_events: int
    n_documents: int


class ArrivalsResponse(Out):
    as_of: date
    available: bool
    items: list[Arrival]


@router.get("/ui/arrivals", response_model=ArrivalsResponse)
def arrivals(
    as_of: Annotated[date, Depends(as_of_param)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ArrivalsResponse:
    root = listener_root(settings)
    if root is None:
        return ArrivalsResponse(as_of=as_of, available=False, items=[])
    try:
        _, rows = read_published(root)
    except OSError as exc:  # a half-written file is replaced atomically; anything else: 503
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "listener read model unavailable"
        ) from exc
    items = [
        Arrival(
            email_id=r["email_id"],
            kind=r["kind"],
            received_at=r["received_at"],
            sent_date=r["sent_date"],
            n_events=int(r["n_events"] or 0),
            n_documents=int(r["n_documents"] or 0),
        )
        for r in rows
        if r["kind"] in ("delay", "confirmation")
        and (r["sent_date"] is None or r["sent_date"] <= as_of)
    ]
    return ArrivalsResponse(as_of=as_of, available=True, items=items)
