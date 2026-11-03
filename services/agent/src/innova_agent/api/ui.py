"""UI read API (docs/ui-api-contract.md). Internal, read-only, as_of-aware."""

import threading
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import planners
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.config import Settings, get_settings
from innova_agent.engine.rules import DEFAULT_RULES_FILE, load_rules
from innova_agent.exports.labels import Lang
from innova_agent.llm.provider import build_provider
from innova_agent.models import User
from innova_agent.readmodel import schemas as s
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.service import ReadService
from innova_agent.readmodel.store import DataStore, DataUnavailableError, signature
from innova_agent.roles import effective_role
from innova_agent.workdays import today_in_rome

router = APIRouter(tags=["ui"], dependencies=[Depends(require_internal_token)])

_services: dict[tuple[str, tuple[tuple[str, float], ...]], ReadService] = {}
_lock = threading.Lock()
MAX_LIMIT = 5000


def rules_config(settings: Settings) -> RulesConfig:
    """Thresholds from config/rules.json (or RULES_FILE); do-not-chase = file ∪ DO_NOT_CHASE."""
    accounts = frozenset(a.strip() for a in settings.do_not_chase.split(",") if a.strip())
    return load_rules(settings.rules_file or DEFAULT_RULES_FILE, do_not_chase=accounts)


def get_service(settings: Annotated[Settings, Depends(get_settings)]) -> ReadService:
    """One service per data version: replacing files in DATA_DIR drops every cache."""
    data_dir = Path(settings.data_dir).resolve()
    key = (str(data_dir), signature(data_dir))
    with _lock:
        service = _services.get(key)
        if service is None:
            try:
                store = DataStore(data_dir)
            except DataUnavailableError as exc:
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
            _services.clear()
            service = ReadService(store, rules_config(settings), build_provider(settings))
            _services[key] = service
    return service


def as_of_param(as_of: Annotated[date | None, Query()] = None) -> date:
    today = today_in_rome()
    if as_of is None:
        return today
    if as_of > today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "as_of cannot be in the future")
    return as_of


ServiceDep = Annotated[ReadService, Depends(get_service)]
AsOfDep = Annotated[date, Depends(as_of_param)]


@router.get("/ui/meta", response_model=s.MetaResponse)
def meta(
    service: ServiceDep, settings: Annotated[Settings, Depends(get_settings)]
) -> s.MetaResponse:
    found = service.meta(today_in_rome())
    return found.model_copy(update={"demo_real_data": settings.demo_real_data})


@router.get("/today", response_model=s.TodayResponse)
def today(service: ServiceDep, as_of: AsOfDep) -> s.TodayResponse:
    return service.today(as_of)


@router.get("/counts", response_model=s.CountsResponse)
def counts(service: ServiceDep, as_of: AsOfDep) -> s.CountsResponse:
    return service.counts(as_of)


@router.get("/lines", response_model=s.LinesResponse)
def lines(
    service: ServiceDep,
    as_of: AsOfDep,
    scope: Literal["at_risk", "open", "all"] = "at_risk",
    horizon_wd: Annotated[int | None, Query(ge=0, le=250)] = None,
    supplier: Annotated[list[str] | None, Query()] = None,
    group: str | None = None,
    state: Annotated[list[s.State] | None, Query()] = None,
    risk_min: Annotated[int | None, Query(ge=0, le=100)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 500,
    offset: Annotated[int, Query(ge=0)] = 0,
    planner: Annotated[int | None, Query(ge=1)] = None,
    session: SessionDep = None,  # type: ignore[assignment]  # only used with `planner`
) -> s.LinesResponse:
    if planner is not None:
        mine = planners.supplier_accounts(session, planner)
        supplier = [a for a in mine if not supplier or a in supplier] or ["__none__"]
    return service.lines(
        as_of,
        scope=scope,
        horizon_wd=horizon_wd,
        suppliers=supplier,
        group=group,
        states=list(state) if state else None,
        risk_min=risk_min,
        q=q,
        limit=limit,
        offset=offset,
    )


SUPPLIERS_CSV_NAME: dict[Lang, str] = {"it": "kpi-fornitori", "en": "supplier-kpis"}


@router.get("/suppliers.csv")
def suppliers_csv(service: ServiceDep, as_of: AsOfDep, lang: Lang = "it") -> Response:
    """Supplier KPIs in the UI language: headers and decimals in `lang`, `;` in Italian."""
    name = f"{SUPPLIERS_CSV_NAME[lang]}-{as_of}.csv"
    return Response(
        content=service.suppliers_csv(as_of, lang),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/planners", response_model=s.PlannersResponse)
def list_planners(session: SessionDep) -> s.PlannersResponse:
    """Planners with at least one assignment; empty → the UI hides the planner filter."""
    return s.PlannersResponse(
        items=[s.PlannerOut(id=p.id, name=p.name) for p in planners.list_planners(session)]
    )


@router.get("/customer-deliveries", response_model=s.CustomerDeliveriesResponse)
def customer_deliveries(service: ServiceDep, as_of: AsOfDep) -> s.CustomerDeliveriesResponse:
    return service.customer_deliveries(as_of)


@router.get("/lines/{key}", response_model=s.LineDetail)
def line_detail(key: str, service: ServiceDep, as_of: AsOfDep) -> s.LineDetail:
    if key.count("-") != 3:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such line")
    detail = service.line_detail(key, as_of)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such line at this date")
    return detail


@router.get("/emails/{email_id}", response_model=s.EmailDetail)
def email(email_id: int, service: ServiceDep, as_of: AsOfDep) -> s.EmailDetail:
    row = service.store.email(email_id, as_of)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such email at this date")
    return s.EmailDetail(**row)


@router.get("/followups", response_model=s.FollowUpsResponse)
def followups(
    service: ServiceDep,
    as_of: AsOfDep,
    status_: Annotated[Literal["to_approve", "sent"], Query(alias="status")] = "to_approve",
) -> s.FollowUpsResponse:
    return service.followups(as_of, status_)


@router.get("/inbox", response_model=s.InboxResponse)
def inbox(service: ServiceDep, as_of: AsOfDep) -> s.InboxResponse:
    return service.inbox(as_of)


@router.get("/suppliers", response_model=s.SuppliersResponse)
def suppliers(service: ServiceDep, as_of: AsOfDep) -> s.SuppliersResponse:
    return service.suppliers(as_of)


@router.get("/suppliers/{account}", response_model=s.SupplierDetail)
def supplier(account: str, service: ServiceDep, as_of: AsOfDep) -> s.SupplierDetail:
    detail = service.supplier(account, as_of)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such supplier at this date")
    return detail


@router.get("/search", response_model=s.SearchResponse)
def search(
    service: ServiceDep, as_of: AsOfDep, q: Annotated[str, Query(max_length=100)] = ""
) -> s.SearchResponse:
    return service.search(q, as_of)


@router.get("/settings/overview", response_model=s.SettingsOverview)
def settings_overview(
    service: ServiceDep,
    as_of: AsOfDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> s.SettingsOverview:
    try:
        users = [
            s.UserOut(
                id=u.id,
                email=u.email,
                display_name=u.display_name,
                role=effective_role(u.role, settings.role_model).value,
                is_active=u.is_active,
            )
            for u in session.scalars(select(User).order_by(User.id))
        ]
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return service.settings_overview(as_of, users)
