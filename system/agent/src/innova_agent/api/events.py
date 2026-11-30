"""Impact-events API (#11): the day's items of `pipeline.run.run_daily_triage`, announced and
predicted, for Today and the event detail; and the planner's decision on one item.

Read-only over the contract package (`$DATA_DIR/contract/`), except `POST .../decision`, which
appends one row to the audit log through the `log_decision` tool. Nothing is ever sent.
`as_of` is never in the future and never after the package's `export_date`.

Caches: one `ContractData` per data version (`readmodel.store.signature`), and an LRU of
`DailyRun` per (as_of, options), dropped with the data version. One lock guards both and the
runs themselves (the package's DuckDB connection is not shared between threads). A cached
package and a cached run are read without the lock, so a day being computed does not hold up
the calls that need neither.

`GET /ui/day-status` never waits: `ready` when the day's run is cached, else it starts the run in
a background thread and answers `computing` (`failed` once when that run raised; the day's own
call then gives the error). The web polls it and shows "Computing this day…" instead of running
into its 10 s limit (#51).
"""

import logging
import threading
from collections import OrderedDict
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import promise_overlay
from innova_agent.api import access
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events_schemas import (
    DayStatus,
    DecisionEntry,
    DecisionRequest,
    DecisionResponse,
    DecisionsResponse,
    EmailText,
    EventCard,
    EventDetail,
    EventsMeta,
    EventsResponse,
    GroupFilter,
    LinksResponse,
    LiveStatus,
    MrpProposal,
    MrpResponse,
    RiskMeta,
    ScopeInfo,
    SourceFilter,
)
from innova_agent.api.items import describe
from innova_agent.api.ui import as_of_param
from innova_agent.config import Settings, get_settings
from innova_agent.demo import latest_reset_id
from innova_agent.listener import overlay as listener
from innova_agent.machine import MachineLockError
from innova_agent.models import AuditLog
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import last_day_with_items, run_daily_triage
from innova_agent.readmodel.store import signature
from innova_agent.roles import Capability
from innova_agent.scoping import Scope, scoped_run
from innova_agent.sim_mode import active_sim_id
from innova_agent.tools import registry
from innova_agent.tools.context import (
    DECISION_ACTION,
    DECISION_ENTITY,
    AuditDecisionLog,
    ToolContext,
    decision_entity_ids,
    po_line_changed,
)
from innova_agent.tools.models import ArrivalMode, ImpactLink, LogDecisionOutput
from steps.s09_proposal.value import late_links
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError
from steps.shared.data.contract_data import ContractData, open_data
from steps.shared.llm.provider import build_provider
from steps.shared.workdays import today_in_rome, working_days_between

router = APIRouter(tags=["events"], dependencies=[Depends(require_internal_token)])
log = logging.getLogger(__name__)

MAX_RUNS = 32
MAX_LIMIT = 1000
DataKey = tuple[str, tuple[tuple[str, float], ...]]

_lock = threading.RLock()
_data: dict[DataKey, ContractData] = {}
_runs: OrderedDict[tuple[date, PipelineOptions], DailyRun] = OrderedDict()
_item_days: dict[PipelineOptions, date | None] = {}
# the day runs started by /ui/day-status, and those that raised (each reported once)
_status_lock = threading.Lock()
_computing: set[tuple[date, PipelineOptions]] = set()
_failed: set[tuple[date, PipelineOptions]] = set()


def lock() -> threading.RLock:
    """The lock that guards the package's DuckDB connection (held while tools read it)."""
    return _lock


def clear_caches() -> None:
    """Drop every cached package and run (tests; a new data version does it by itself)."""
    with _lock:
        for data in _data.values():
            data.close()
        _data.clear()
        _runs.clear()
        _item_days.clear()
        promise_overlay.reset()
    with _status_lock:
        _failed.clear()


def get_data(settings: Annotated[Settings, Depends(get_settings)]) -> ContractData:
    """The contract package of DATA_DIR, opened once per data version; 503 when missing or
    invalid (the message names no value)."""
    data_dir = Path(settings.data_dir).resolve()
    key = (str(data_dir), signature(data_dir))
    cached = _data.get(key)  # no lock: a day run holds it for seconds
    if cached is not None:
        return cached
    with _lock:
        data = _data.get(key)
        if data is None:
            try:
                data = open_data(data_dir)
            except MachineLockError as exc:  # the message names the path and the fix only
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
            except (ContractError, OSError) as exc:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, "contract package unavailable"
                ) from exc
            clear_caches()
            _data[key] = data
    return data


DataDep = Annotated[ContractData, Depends(get_data)]


def as_of_in_data(data: DataDep, as_of: Annotated[date, Depends(as_of_param)]) -> date:
    if as_of > data.export_date:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "as_of is after the data export date"
        )
    return as_of


AsOfDep = Annotated[date, Depends(as_of_in_data)]


def _promises(settings: Settings) -> tuple[promise_overlay.Promise, ...]:
    """The recorded confirmed promises (`promise_overlay.sync`, run lock held); 503 when the
    database cannot be read (the message names no value)."""
    try:
        return promise_overlay.sync(settings, _runs, _item_days)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc


def day_run(
    data: ContractData, as_of: date, options: PipelineOptions, settings: Settings
) -> DailyRun:
    """The cached `run_daily_triage(as_of, options)` (LRU of `MAX_RUNS`)."""
    key = (as_of, options)
    with _lock:
        listener.sync_runs(settings, _runs, _item_days)  # the mail listener's new events
        promises = _promises(settings)  # the recorded confirmed promises
        run = _runs.get(key)
        if run is None:
            run = run_daily_triage(
                promise_overlay.with_cases(listener.with_listener(data, settings), promises),
                as_of,
                options,
                provider=build_provider(settings),
            )
            run = promise_overlay.mark(run, promises)
            _runs[key] = run
            while len(_runs) > MAX_RUNS:
                _runs.popitem(last=False)
        else:
            _runs.move_to_end(key)
    return run


def scope_of(
    data: DataDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    x_user_id: Annotated[str | None, Header()] = None,
) -> Scope | None:
    """The caller's planner scope (`api.access.user_scope`); None = every supplier."""
    with _lock:  # the buyer-code items are read from the package
        return access.user_scope(session, settings, data, x_user_id)


ScopeDep = Annotated[Scope | None, Depends(scope_of)]


def run_for(
    data: DataDep,
    as_of: AsOfDep,
    settings: Annotated[Settings, Depends(get_settings)],
    scope: ScopeDep,
    mode: ArrivalMode = "announced",
) -> DailyRun:
    """The day's run as the caller may see it: out-of-scope items are dropped, so every endpoint
    on an item answers 404 for them (never 403: their existence does not leak)."""
    options = replace(PipelineOptions.from_settings(settings), mode=mode)
    return scoped_run(day_run(data, as_of, options, settings), scope)


RunDep = Annotated[DailyRun, Depends(run_for)]


def item_of(run: DailyRun, key: str) -> DayItem:
    found = next((i for i in run.items if i.key == key), None)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such event on this day")
    return found


def item_day(data: ContractData, options: PipelineOptions) -> date | None:
    """The cached `last_day_with_items` up to the package's last complete day."""
    if options in _item_days:  # no lock: a day run holds it for seconds
        return _item_days[options]
    with _lock:
        settings = get_settings()
        listener.sync_runs(settings, _runs, _item_days)
        promises = _promises(settings)
        if options not in _item_days:
            _item_days[options] = last_day_with_items(
                promise_overlay.with_cases(listener.with_listener(data, settings), promises),
                data.last_complete_day,
                options,
            )
        return _item_days[options]


def warm_up(settings: Settings) -> None:
    """Open the package, find Today's default day and run it once, so the first planner call
    reads cached results. On the live package the first read builds the engine's links for
    every delay event (~9.5 s, most of it the customer-link climb), more than the web's 10 s
    limit allows on top of the day's run. Run in a background thread at API start (`api.main`);
    a request that arrives meanwhile waits on the lock and then reads the same caches, never
    builds them twice (the web gives `/ui/events-meta`, the call that waits, a longer limit)."""
    try:
        data = get_data(settings)
    except HTTPException as exc:  # no or invalid package: every endpoint answers this 503 itself
        log.info("warm-up skipped: the package is unavailable (%s)", exc.status_code)
        return
    options = PipelineOptions.from_settings(settings)  # mode announced, as the SPA opens
    try:
        day = item_day(data, options)
        if day is not None:
            day_run(data, day, options, settings)
    except HTTPException as exc:  # e.g. the promises' database is not up yet: a call retries
        log.info("warm-up skipped: %s", exc.status_code)
        return
    log.info("warm-up done")


DayState = Literal["ready", "computing", "failed"]


def day_state(settings: Settings, as_of: date, options: PipelineOptions) -> DayState:
    """`ready` when the run of (as_of, options) is cached; else start it in the background (once)
    and answer `computing`. Never takes the package lock."""
    key = (as_of, options)
    if key in _runs:
        return "ready"
    with _status_lock:
        if key in _failed:
            _failed.discard(key)
            return "failed"
        if key not in _computing:
            _computing.add(key)
            threading.Thread(
                target=_compute_day, args=(settings, as_of, options), name="day-run", daemon=True
            ).start()
    return "computing"


def _compute_day(settings: Settings, as_of: date, options: PipelineOptions) -> None:
    key = (as_of, options)
    try:
        data = get_data(settings)
        if as_of > data.export_date:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "after the export date")
        day_run(data, as_of, options, settings)
    except Exception as exc:  # reported as `failed`; the day's own call raises it again
        log.info("day run in the background failed (%s)", type(exc).__name__)
        with _status_lock:
            _failed.add(key)
    finally:
        with _status_lock:
            _computing.discard(key)


@router.get("/ui/day-status", response_model=DayStatus)
def day_status(
    as_of: Annotated[date, Depends(as_of_param)],
    settings: Annotated[Settings, Depends(get_settings)],
    mode: ArrivalMode = "announced",
) -> DayStatus:
    """Is the day's run ready? Never waits for it (see the module doc)."""
    options = replace(PipelineOptions.from_settings(settings), mode=mode)
    return DayStatus(as_of=as_of, mode=mode, state=day_state(settings, as_of, options))


@router.get("/ui/events-meta", response_model=EventsMeta)
def events_meta(data: DataDep, settings: Annotated[Settings, Depends(get_settings)]) -> EventsMeta:
    options = PipelineOptions.from_settings(settings)
    return EventsMeta(
        export_date=data.export_date,
        data_through=data.data_through,
        last_complete_day=data.last_complete_day,
        last_day_with_items=item_day(data, options),
        synthetic=data.synthetic,
        demo_available=data.synthetic or settings.demo_real_data,
        show_email_text=settings.show_email_text and "email_bodies" in data.tables,
        tables=data.tables,
        risk=RiskMeta(scored_by=options.risk_scored_by, selection=options.risk_selection_text),
        sim_id=active_sim_id(settings),
        mode=settings.app_mode,
        live=_live_status(data, settings) if settings.app_mode == "live" else None,
    )


def _live_status(data: ContractData, settings: Settings) -> LiveStatus:
    """How fresh the live package is: its age in Italian working days and the contract check's
    stale feeds (`check_package`). A night that fails keeps yesterday's package, so a failed
    update shows as age."""
    package = data.package
    written = package.manifest.get("generated_at")
    if written:
        updated_at = datetime.fromisoformat(str(written))
    else:
        mtime = (package.root / cs.MANIFEST).stat().st_mtime
        updated_at = datetime.fromtimestamp(mtime, tz=UTC)
    age = max(working_days_between(data.export_date, today_in_rome()), 0)
    feeds = tuple(sorted({entry.split(":", 1)[0] for entry in package.stale}))
    return LiveStatus(
        updated_at=updated_at,
        age_workdays=age,
        stale_feeds=feeds,
        stale=age > settings.live_stale_workdays or bool(feeds),
    )


@router.get("/ui/events", response_model=EventsResponse)
def events(
    run: RunDep,
    scope: ScopeDep,
    settings: Annotated[Settings, Depends(get_settings)],
    mode: ArrivalMode = "announced",
    source: SourceFilter = "all",
    group: GroupFilter = "all",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 200,
) -> EventsResponse:
    kept = [
        i
        for i in run.items
        if (source == "all" or i.source == source) and (group == "all" or i.group == group)
    ]
    shown = kept[:limit]
    return EventsResponse(
        as_of=run.as_of,
        mode=mode,
        summary=run.summary,
        items=tuple(EventCard.of(i) for i in shown),
        scope=None
        if scope is None
        else ScopeInfo(suppliers=len(scope.suppliers), buyer_codes=len(scope.buyer_codes)),
        item_descriptions=describe(settings.data_dir, (i.event.item for i in shown)),
    )


@router.get("/ui/events/{key}", response_model=EventDetail)
def event_detail(
    key: str, run: RunDep, settings: Annotated[Settings, Depends(get_settings)]
) -> EventDetail:
    """The run's item, unchanged, plus `text` (it/en display text of its English strings) and
    the description of its item."""
    item = item_of(run, key)
    return EventDetail.of(item, describe(settings.data_dir, [item.event.item]))


@router.get("/ui/events/{key}/email-text", response_model=EmailText)
def event_email_text(
    key: str,
    run: RunDep,
    data: DataDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> EmailText:
    """The text of the item's email (optional `email_bodies`, on-prem / demo only). 404 unless
    SHOW_EMAIL_TEXT=true and the body exists. Never logged: no log line names the body."""
    if not settings.show_email_text:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "email text is off")
    item = item_of(run, key)
    if item.source != "announced":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no email for this item")
    with _lock:
        body = data.email_body(item.event.email_id)
    if body is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no email text")
    return EmailText(key=item.key, email_id=item.event.email_id, body=body)


MAX_LINKS_PAGE = 5000


@router.get("/ui/events/{key}/links", response_model=LinksResponse)
def event_links(
    key: str,
    run: RunDep,
    settings: Annotated[Settings, Depends(get_settings)],
    mode: ArrivalMode = "announced",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int | None, Query(ge=1, le=MAX_LINKS_PAGE)] = None,
) -> LinksResponse:
    """The item's impact links in engine order; optional paging (`offset`, `limit`), all of
    them by default. `total` and the customer-line counts are over all links, before paging."""
    item = item_of(run, key)
    links = item.impact.links
    end = None if limit is None else offset + limit
    page = links[offset:end]
    lines, late = customer_line_counts(links)
    return LinksResponse(
        as_of=run.as_of,
        mode=mode,
        key=item.key,
        event_id=item.event_id,
        event_key=item.event_key,
        items=page,
        total=len(links),
        customer_lines_total=lines,
        customer_lines_late=late,
        item_descriptions=describe(
            settings.data_dir, (code for x in page for code in (x.need_item, x.prod_item))
        ),
    )


def customer_line_counts(links: tuple[ImpactLink, ...]) -> tuple[int, int]:
    """(distinct customer lines, of which late) over the links; late is the engine's one rule
    (`late_links`: a hit link with a negative margin), as Customer deliveries counts it."""
    lines: dict[tuple[str | None, str, str | None], bool] = {}
    for link in links:
        if link.cn is None:
            continue
        key = (link.ca, link.cn, link.cr)
        late = bool(late_links([{"hit": link.hit, "customer_slack": link.customer_slack}]))
        lines[key] = lines.get(key, False) or late
    return len(lines), sum(lines.values())


@router.get("/ui/events/{key}/mrp", response_model=MrpResponse)
def event_mrp(key: str, run: RunDep, data: DataDep) -> MrpResponse:
    """Cyberplan's proposal for the production orders of the item's links (`mrp_moves`, the
    latest move message exported on or before as_of), next to our estimate of their new
    completion. Two separate numbers: the engine never reads `mrp_moves`."""
    item = item_of(run, key)
    ours: dict[str, ImpactLink] = {}
    for link in item.impact.links:
        if link.prod_code is None:
            continue
        seen = ours.get(link.prod_code)
        if seen is None or (link.new_completion or date.min) > (seen.new_completion or date.min):
            ours[link.prod_code] = link
    with _lock:
        moves = data.mrp_moves(ours, run.as_of)
    items = []
    for code in sorted(ours):
        move = moves.get(code.strip().upper())
        if move is None:
            continue
        link = ours[code]
        items.append(
            MrpProposal(
                prod_code=code,
                prod_item=link.prod_item,
                new_completion=link.new_completion,
                mrp_due=move["proposed_due"],
                mrp_start=move["proposed_start"],
                mrp_qty=move["qty"],
                mrp_exported_on=move["exported_on"],
            )
        )
    return MrpResponse(
        as_of=run.as_of,
        key=item.key,
        event_key=item.event_key,
        orders=len(ours),
        with_proposal=len(items),
        items=tuple(items),
    )


@router.post(
    "/ui/events/{key}/decision",
    response_model=DecisionResponse,
    dependencies=[Depends(access.require(Capability.ACT_ON_EVENTS))],
)
def event_decision(
    key: str,
    body: DecisionRequest,
    run: RunDep,
    data: DataDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DecisionResponse:
    """Record the planner's decision on the item's proposal (audit log only; nothing sent). In
    simulation mode the row carries `details.sim_id`."""
    item = item_of(run, key)
    require_same_event(item, body.event_key)
    decisions = AuditDecisionLog(session, sim_id=active_sim_id(settings))
    ctx = ToolContext(data=data, decisions=decisions)
    payload = {
        "event_id": item.event_id,
        "event_key": item.event_key,
        "po_line": item.event.po_line.model_dump(),
        "proposal": item.proposal.action,
        "planner_action": body.planner_action,
        "reason": body.reason,
        "actor": body.actor,
        "as_of": run.as_of.isoformat(),
    }
    try:
        logged = registry.call(ctx, "log_decision", payload)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    if not isinstance(logged, LogDecisionOutput):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "decision refused")
    return DecisionResponse(
        entry_id=logged.entry_id,
        logged_at=logged.logged_at,
        event_id=logged.event_id,
        event_key=item.event_key,
        proposal=item.proposal.action,
    )


def require_same_event(item: DayItem, event_key: str) -> None:
    """409 when the route's key now names another event than the one the planner saw.

    Route keys are night row numbers (`announced-<event_id>`); after a new night the same key can
    be another event, so a decision or draft use posted from an open page would land on it.
    """
    if event_key != item.event_key:
        raise HTTPException(status.HTTP_409_CONFLICT, "the item changed since the page was loaded")


MAX_DECISIONS = 200


@router.get("/ui/events/{key}/decisions", response_model=DecisionsResponse)
def event_decisions(
    key: str,
    run: RunDep,
    data: DataDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DecisionsResponse:
    """The decisions logged on this item of this day, oldest first (audit log, read-only).

    Matched on the item's stable `event_key`, and on its bare event id for rows logged before
    the key existed (16 Nov 2026; those rows are read, never rewritten). Filtered on the day as
    well: predicted keys are ranks of the day's risk list, so the same key is another PO line on
    another day; and replay never shows a later decision.
    A row that stored another PO line than the item's current one (a re-link moved a line-level
    key since) goes to `stale_items`, not `items`: it is not this item's decision. Rows without a
    stored PO line (before 16 Nov 2026) stay in `items`.
    In demo mode (synthetic package, or DEMO_REAL_DATA=true), decisions before the latest demo
    reset naming the item are hidden
    (`innova_agent.demo`; the rows stay in the append-only log).
    """
    item = item_of(run, key)
    try:
        demo_mode = data.synthetic or settings.demo_real_data
        after = (
            latest_reset_id(session, item.event_key, item.event_id, run.as_of) if demo_mode else 0
        )
        rows = session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == DECISION_ENTITY,
                AuditLog.action == DECISION_ACTION,
                AuditLog.entity_id.in_(decision_entity_ids(item.event_key, item.event_id)),
                AuditLog.details["as_of"].astext == run.as_of.isoformat(),
                AuditLog.id > after,
            )
            .order_by(AuditLog.id)
            .limit(MAX_DECISIONS)
        ).all()
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    current = item.event.po_line.key
    stale = {row.id for row in rows if po_line_changed(row.details, current)}
    return DecisionsResponse(
        as_of=run.as_of,
        key=item.key,
        event_id=item.event_id,
        event_key=item.event_key,
        items=tuple(_decision_entry(row) for row in rows if row.id not in stale),
        stale_items=tuple(_decision_entry(row) for row in rows if row.id in stale),
    )


def _decision_entry(row: AuditLog) -> DecisionEntry:
    return DecisionEntry(
        id=row.id,
        at=row.at,
        actor=row.actor,
        planner_action=str(row.details.get("planner_action", "")),
        reason=str(row.details.get("reason", "")),
        proposal=str(row.details.get("proposal", "")),
        sim_id=str(sim_id) if (sim_id := row.details.get("sim_id")) else None,
    )
