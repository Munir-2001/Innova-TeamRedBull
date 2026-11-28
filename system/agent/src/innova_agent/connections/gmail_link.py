"""The Gmail connection in the database: settings, consent start and finish, disconnect, and the
listener's mail source built from it.

Stored: `config` = client id, redirect URI, the connected account address (shown in Settings only,
never logged or audited), connected_at, history_id, last_sync_at; `secret` = client secret and
refresh token (encrypted).
"""

from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete
from sqlalchemy.orm import Session

from innova_agent.connections import crypto, store
from innova_agent.connections import gmail as oauth
from innova_agent.models import ConnectionOAuthState
from steps.s01_email_in.gmail import GmailApiError, GmailClient
from steps.s01_email_in.sources import GmailSource

KIND: store.Kind = "gmail"


class GmailSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    client_id: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9._\-]*$")
    redirect_uri: str = Field(default="", max_length=500)

    @field_validator("redirect_uri")
    @classmethod
    def _redirect(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return value
        local = value.startswith(("http://localhost", "http://127.0.0.1"))
        if not (value.startswith("https://") or local):
            raise ValueError("the redirect URI must use https (http only for localhost)")
        if not value.split("?")[0].endswith(oauth.CALLBACK_PATH):
            raise ValueError(f"the redirect URI must end with {oauth.CALLBACK_PATH}")
        return value


class ConsentRefused(RuntimeError):
    """The consent cannot start or finish; the message is a short code."""


def settings_of(config: dict[str, Any]) -> GmailSettings:
    return GmailSettings(
        client_id=str(config.get("client_id", "")), redirect_uri=str(config.get("redirect_uri", ""))
    )


def start(session: Session, box: crypto.SecretBox, user_id: int) -> tuple[str, str]:
    """A new consent: (Google's URL, state). The state's hash, the admin and the encrypted PKCE
    verifier are stored; older pending consents of the same admin are dropped."""
    row = store.get(session, KIND)
    config = settings_of(row.config if row else {})
    if not config.client_id or not config.redirect_uri:
        raise ConsentRefused("settings_missing")
    if "client_secret" not in store.secrets_of(row, box):
        raise ConsentRefused("client_secret_missing")
    session.execute(
        delete(ConnectionOAuthState).where(
            (ConnectionOAuthState.user_id == user_id)
            | (ConnectionOAuthState.expires_at < store.now())
        )
    )
    state, verifier = oauth.new_state(), oauth.new_verifier()
    session.add(
        ConnectionOAuthState(
            state_hash=oauth.state_hash(state),
            kind=KIND,
            user_id=user_id,
            verifier=box.seal({"verifier": verifier}),
            expires_at=store.now() + oauth.STATE_TTL,
        )
    )
    session.flush()
    return oauth.consent_url(config.client_id, config.redirect_uri, state, verifier), state


def finish(
    session: Session,
    box: crypto.SecretBox,
    http: httpx.Client,
    *,
    user_id: int,
    state: str,
    code: str,
    actor: str,
) -> str:
    """Check the state (this admin, not expired, single use), trade the code, store the refresh
    token encrypted. Returns the connected account address (for the UI only)."""
    pending = session.get(ConnectionOAuthState, oauth.state_hash(state))
    if pending is None or pending.kind != KIND:
        raise ConsentRefused("state_unknown")
    # single use, whatever happens next: committed now, so a failure below cannot roll it back
    session.delete(pending)
    session.commit()
    if pending.user_id != user_id:
        raise ConsentRefused("state_other_user")
    if pending.expires_at < store.now():
        raise ConsentRefused("state_expired")
    verifier = box.open(pending.verifier)["verifier"]
    row = store.get(session, KIND)
    config = settings_of(row.config if row else {})
    secrets = store.secrets_of(row, box)
    tokens = oauth.exchange_code(
        http,
        client_id=config.client_id,
        client_secret=secrets.get("client_secret", ""),
        redirect_uri=config.redirect_uri,
        code=code,
        verifier=verifier,
    )
    refresh_token = tokens.refresh_token or ""
    client = GmailClient(lambda _force: tokens.access_token, http)
    try:
        profile = client.profile()
    except GmailApiError as exc:
        oauth.revoke(http, refresh_token)
        raise oauth.OAuthError(f"profile_{exc.code}") from None
    now = store.now()
    store.save(
        session,
        KIND,
        config={
            **(row.config if row else {}),
            "account": str(profile.get("emailAddress", "")),
            "connected_at": now.isoformat(),
            "history_id": str(profile.get("historyId", "")) or None,
            "last_sync_at": None,
        },
        secrets={"refresh_token": refresh_token},
        box=box,
        actor=actor,
        status="connected",
    )
    store.mark(session, KIND, status="connected", error_class=None, tested=True)
    store.record(session, actor, KIND, "connect", outcome="ok")
    return str(profile.get("emailAddress", ""))


def disconnect(
    session: Session, box: crypto.SecretBox, http: httpx.Client, *, actor: str
) -> str | None:
    """Revoke the refresh token at Google and delete it here (also when the revoke fails: the
    error class says so, so the admin can remove the grant in the Google account)."""
    row = store.get(session, KIND)
    token = store.secrets_of(row, box).get("refresh_token")
    if row is None or token is None:
        return None
    revoke_error: str | None = None
    try:
        oauth.revoke(http, token)
    except oauth.OAuthError as exc:
        revoke_error = f"revoke_{exc.code}"[:80]
    config = {k: v for k, v in row.config.items() if k not in ("account", "history_id")}
    store.save(
        session,
        KIND,
        config={**config, "connected_at": None},
        secrets={"refresh_token": None},
        box=box,
        actor=actor,
        status="disconnected",
    )
    store.mark(session, KIND, status="disconnected", error_class=revoke_error)
    outcome = "ok" if revoke_error is None else "revoke_failed"
    store.record(session, actor, KIND, "disconnect", outcome=outcome, error_class=revoke_error)
    return revoke_error


def source_for(
    session: Session,
    box: crypto.SecretBox,
    http: httpx.Client,
    *,
    since: date | None,
    today: date,
    on_sync: Callable[[str], None],
) -> GmailSource:
    """The listener's Gmail source from the stored connection; ConsentRefused('not_connected')
    when no account is connected. `since` (the CLI's --since) forces a backfill from that day;
    otherwise the stored history id goes on from the last sync (from today when none)."""
    row = store.get(session, KIND)
    secrets = store.secrets_of(row, box)
    if row is None or "refresh_token" not in secrets:
        raise ConsentRefused("not_connected")
    config = settings_of(row.config)
    tokens = oauth.AccessTokens(
        http,
        client_id=config.client_id,
        client_secret=secrets.get("client_secret", ""),
        refresh_token=secrets["refresh_token"],
    )
    history = None if since is not None else row.config.get("history_id")
    return GmailSource(
        GmailClient(tokens, http),
        since=since or today,
        history_id=str(history) if history else None,
        on_sync=on_sync,
    )


def record_sync(session: Session, history_id: str) -> None:
    """After a poll: the new history id and the time (Settings shows 'last sync')."""
    store.mark(
        session,
        KIND,
        status="connected",
        error_class=None,
        config_updates={"history_id": history_id, "last_sync_at": store.now().isoformat()},
    )
