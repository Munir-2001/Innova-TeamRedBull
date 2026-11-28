"""Connections API (admin): the ERP database (export job) and Gmail (OAuth, read-only).

- `GET  /ui/admin/connections`: both connections, their non-secret settings and states; secrets
  only as `*_saved` flags. `configured` is false while CONNECTIONS_KEY is unset: then every save,
  test, export and consent answers 409 `not_configured` and nothing is stored.
- `PUT  /ui/admin/connections/erp`: the ERP settings; `password` replaces the saved one when given
  (write-only: never returned, logged or audited).
- `POST /ui/admin/connections/erp/test`: connect with a short timeout, read-only, `SELECT 1`.
- `POST /ui/admin/connections/erp/export`: queue an export run (jobs table), run it in the
  background; 409 `busy` while another runs.
- `PUT  /ui/admin/connections/gmail`: OAuth client id, redirect URI, `client_secret` (write-only).
- `POST /ui/admin/connections/gmail/start`: Google's consent URL and the `state` (the web keeps it
  in an http-only cookie and gives the browser the URL only).
- `POST /ui/admin/connections/gmail/callback`: the code and state of Google's redirect; the state
  must belong to this admin, unexpired, single use.
- `POST /ui/admin/connections/gmail/disconnect`: revoke at Google, delete the refresh token.

All need `manage_users` (`admin.AdminDep`). Each save, test, export and consent writes one audit
row (who, which connection, outcome, changed field names; never a value).
"""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from innova_agent.api.access import SettingsDep
from innova_agent.api.admin import AdminDep
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events_schemas import Out
from innova_agent.config import Settings
from innova_agent.connections import crypto, gmail_link, runs, store
from innova_agent.connections import gmail as oauth
from innova_agent.connections.erp import ErpConfig, ErpEngine, Schedule, probe_connection
from innova_agent.connections.export_job import MapError, load_map
from innova_agent.models import Connection, Job

router = APIRouter(tags=["connections"], dependencies=[Depends(require_internal_token)])
PREFIX = "/ui/admin/connections"


def google_http() -> Iterator[httpx.Client]:
    """The HTTP client for Google (a dependency, so tests swap in a mock transport)."""
    with oauth.http_client() as client:
        yield client


GoogleHttp = Annotated[httpx.Client, Depends(google_http)]


# ---------------------------------------------------------------- views
class ExportView(Out):
    id: int
    status: str = Field(description="queued | running | succeeded | failed")
    outcome: str | None = Field(description="succeeded | unmapped | incomplete | failed")
    trigger: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    counts: dict[str, int]
    unmapped: tuple[str, ...]
    error_class: str | None


class ErpView(Out):
    engine: ErpEngine
    host: str
    port: int | None
    database: str
    username: str
    tls: bool
    readonly_login: bool
    output_dir: str
    schedule: Schedule
    password_saved: bool
    status: str
    last_tested_at: datetime | None
    last_error_class: str | None
    updated_at: datetime | None
    export_enabled: bool = Field(description="ERP_EXPORT_ROOT is set")
    unmapped: tuple[str, ...] = Field(description="required contract tables still TODO in the map")
    last_export: ExportView | None


class GmailView(Out):
    client_id: str
    redirect_uri: str
    client_secret_saved: bool
    connected: bool
    account: str | None = Field(description="the connected address: shown here only, never logged")
    status: str
    connected_at: str | None
    last_sync_at: str | None
    last_error_class: str | None
    scope: str


class ConnectionsView(Out):
    configured: bool = Field(description="CONNECTIONS_KEY is set: secrets can be saved")
    erp: ErpView
    gmail: GmailView


class ProbeView(Out):
    ok: bool
    error_class: str | None
    tested_at: datetime | None


class StartView(Out):
    auth_url: str
    state: str


# ---------------------------------------------------------------- bodies
class ErpSave(Out):
    engine: ErpEngine = "mssql"
    host: str = Field(default="", max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = Field(default="", max_length=128)
    username: str = Field(default="", max_length=128)
    tls: bool = False
    readonly_login: bool = False
    output_dir: str = Field(default="", max_length=1024)
    schedule: Schedule = Field(default_factory=Schedule)
    password: str | None = Field(default=None, max_length=512, description="write-only")


class GmailSave(Out):
    client_id: str = Field(default="", max_length=200)
    redirect_uri: str = Field(default="", max_length=500)
    client_secret: str | None = Field(default=None, max_length=512, description="write-only")


class Callback(Out):
    state: str = Field(min_length=20, max_length=200)
    code: str = Field(min_length=1, max_length=2000)


# ---------------------------------------------------------------- helpers
def _actor(user: Any) -> str:
    return f"user:{user.id}"


def _box(settings: Settings) -> crypto.SecretBox:
    try:
        return crypto.box_for(settings)
    except crypto.NotConfigured:
        raise HTTPException(status.HTTP_409_CONFLICT, "not_configured") from None


def _secrets(row: Connection | None, settings: Settings) -> dict[str, str]:
    """The secret names only matter here (`*_saved`); an unreadable store counts as empty."""
    if row is None or row.secret is None:
        return {}
    try:
        return store.secrets_of(row, crypto.box_for(settings))
    except (crypto.NotConfigured, crypto.SecretUnreadable):
        return {}


def _export_view(job: Job | None) -> ExportView | None:
    if job is None:
        return None
    result = job.result or {}
    return ExportView(
        id=job.id,
        status=job.status.value,
        outcome=result.get("status"),
        trigger=(job.params or {}).get("trigger"),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        counts={str(k): int(v) for k, v in result.get("counts", {}).items()},
        unmapped=tuple(result.get("unmapped", ())),
        error_class=result.get("error_class") or job.error,
    )


def _map_unmapped(settings: Settings) -> tuple[str, ...]:
    try:
        return load_map(settings.erp_export_map).unmapped(required=True)
    except MapError:
        return ("map_invalid",)


def _erp_view(session: SessionDep, settings: Settings) -> ErpView:
    row = store.get(session, "erp_db")
    cfg = ErpConfig.model_validate(row.config) if row else ErpConfig()
    return ErpView(
        **cfg.model_dump(),
        password_saved="password" in _secrets(row, settings),
        status=row.status if row else "not_configured",
        last_tested_at=row.last_tested_at if row else None,
        last_error_class=row.last_error_class if row else None,
        updated_at=row.updated_at if row else None,
        export_enabled=bool(settings.erp_export_root.strip()),
        unmapped=_map_unmapped(settings),
        last_export=_export_view(runs.last_run(session)),
    )


def _gmail_view(session: SessionDep, settings: Settings) -> GmailView:
    row = store.get(session, "gmail")
    config = row.config if row else {}
    secrets = _secrets(row, settings)
    connected = "refresh_token" in secrets
    return GmailView(
        client_id=str(config.get("client_id", "")),
        redirect_uri=str(config.get("redirect_uri", "")),
        client_secret_saved="client_secret" in secrets,
        connected=connected,
        account=str(config.get("account")) if connected and config.get("account") else None,
        status=row.status if row else "not_configured",
        connected_at=config.get("connected_at") if connected else None,
        last_sync_at=config.get("last_sync_at") if connected else None,
        last_error_class=row.last_error_class if row else None,
        scope=oauth.SCOPE,
    )


def _db(exc: SQLAlchemyError) -> HTTPException:
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable")


# ---------------------------------------------------------------- routes
@router.get(PREFIX, response_model=ConnectionsView)
def connections(_: AdminDep, session: SessionDep, settings: SettingsDep) -> ConnectionsView:
    try:
        return ConnectionsView(
            configured=crypto.configured(settings),
            erp=_erp_view(session, settings),
            gmail=_gmail_view(session, settings),
        )
    except SQLAlchemyError as exc:
        raise _db(exc) from exc


@router.put(f"{PREFIX}/erp", response_model=ErpView)
def save_erp(
    body: ErpSave, caller: AdminDep, session: SessionDep, settings: SettingsDep
) -> ErpView:
    box = _box(settings)
    values = body.model_dump(exclude={"password"})
    try:
        cfg = ErpConfig.model_validate(values)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid settings") from exc
    password = body.password if body.password else None
    try:
        row = store.get(session, "erp_db")
        has_password = password is not None or "password" in _secrets(row, settings)
        state = "saved" if cfg.complete and has_password else "incomplete"
        store.save(
            session,
            "erp_db",
            config=cfg.model_dump(mode="json"),
            secrets={"password": password} if password is not None else {},
            box=box,
            actor=_actor(caller),
            status=state,
        )
        return _erp_view(session, settings)
    except crypto.SecretUnreadable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "secret_unreadable") from exc
    except SQLAlchemyError as exc:
        raise _db(exc) from exc


@router.post(f"{PREFIX}/erp/test", response_model=ProbeView)
def test_erp(caller: AdminDep, session: SessionDep, settings: SettingsDep) -> ProbeView:
    box = _box(settings)
    row = store.get(session, "erp_db")
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no_connection")
    try:
        password = store.secrets_of(row, box).get("password")
    except crypto.SecretUnreadable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "secret_unreadable") from exc
    result = probe_connection(ErpConfig.model_validate(row.config), password)
    marked = store.mark(
        session,
        "erp_db",
        status="ok" if result.ok else "error",
        error_class=result.error_class,
        tested=True,
    )
    store.record(
        session,
        _actor(caller),
        "erp_db",
        "test",
        outcome="ok" if result.ok else "error",
        error_class=result.error_class,
    )
    return ProbeView(
        ok=result.ok,
        error_class=result.error_class,
        tested_at=marked.last_tested_at if marked else None,
    )


@router.post(f"{PREFIX}/erp/export", response_model=ExportView)
def export_erp(
    caller: AdminDep, session: SessionDep, settings: SettingsDep, background: BackgroundTasks
) -> ExportView:
    try:
        job = runs.queue(session, settings, trigger="manual", actor=_actor(caller))
    except runs.RunRefused as exc:
        code = str(exc)
        raise HTTPException(
            status.HTTP_404_NOT_FOUND if code == "no_connection" else status.HTTP_409_CONFLICT,
            code,
        ) from None
    view = _export_view(job)
    session.commit()  # the background run reads the queued row from its own session
    background.add_task(runs.execute, job.id, settings, actor=_actor(caller))
    assert view is not None
    return view


@router.put(f"{PREFIX}/gmail", response_model=GmailView)
def save_gmail(
    body: GmailSave, caller: AdminDep, session: SessionDep, settings: SettingsDep
) -> GmailView:
    box = _box(settings)
    try:
        cfg = gmail_link.GmailSettings(client_id=body.client_id, redirect_uri=body.redirect_uri)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid settings") from exc
    try:
        row = store.get(session, "gmail")
        config = {**(row.config if row else {}), **cfg.model_dump()}
        secret = body.client_secret if body.client_secret else None
        current = store.secrets_of(row, box)
        connected = "refresh_token" in current
        store.save(
            session,
            "gmail",
            config=config,
            secrets={"client_secret": secret} if secret is not None else {},
            box=box,
            actor=_actor(caller),
            status="connected" if connected else "saved",
        )
        return _gmail_view(session, settings)
    except crypto.SecretUnreadable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "secret_unreadable") from exc
    except SQLAlchemyError as exc:
        raise _db(exc) from exc


@router.post(f"{PREFIX}/gmail/start", response_model=StartView)
def start_gmail(caller: AdminDep, session: SessionDep, settings: SettingsDep) -> StartView:
    box = _box(settings)
    try:
        url, state = gmail_link.start(session, box, caller.id)
    except gmail_link.ConsentRefused as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except crypto.SecretUnreadable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "secret_unreadable") from exc
    store.record(session, _actor(caller), "gmail", "consent_start", outcome="ok")
    return StartView(auth_url=url, state=state)


@router.post(f"{PREFIX}/gmail/callback", response_model=GmailView)
def callback_gmail(
    body: Callback,
    caller: AdminDep,
    session: SessionDep,
    settings: SettingsDep,
    http: GoogleHttp,
) -> GmailView:
    box = _box(settings)
    try:
        gmail_link.finish(
            session, box, http, user_id=caller.id, state=body.state, code=body.code,
            actor=_actor(caller),
        )  # fmt: skip
    except (gmail_link.ConsentRefused, oauth.OAuthError, crypto.SecretUnreadable) as exc:
        code = exc.code if isinstance(exc, oauth.OAuthError) else str(exc)
        if isinstance(exc, crypto.SecretUnreadable):
            code = "secret_unreadable"
        session.rollback()  # the state's deletion is already committed
        store.mark(session, "gmail", status="error", error_class=code[:80])
        store.record(session, _actor(caller), "gmail", "connect", outcome="error", error_class=code)
        session.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, code) from None
    return _gmail_view(session, settings)


@router.post(f"{PREFIX}/gmail/disconnect", response_model=GmailView)
def disconnect_gmail(
    caller: AdminDep, session: SessionDep, settings: SettingsDep, http: GoogleHttp
) -> GmailView:
    box = _box(settings)
    try:
        gmail_link.disconnect(session, box, http, actor=_actor(caller))
    except crypto.SecretUnreadable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "secret_unreadable") from exc
    return _gmail_view(session, settings)
