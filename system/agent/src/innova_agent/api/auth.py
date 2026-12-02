"""Internal auth endpoints used by the web app (credentials check, session re-validation)."""

import logging
import time
from collections import deque
from collections.abc import Callable
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from innova_agent import audit, roles, users
from innova_agent.api.access import SettingsDep, as_model
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.models import Role

router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(require_internal_token)])
log = logging.getLogger(__name__)

MAX_ATTEMPTS_PER_EMAIL = 5
MAX_ATTEMPTS_GLOBAL = 100  # caps password spraying across many emails
ATTEMPT_WINDOW_S = 15 * 60
MAX_TRACKED_KEYS = 10_000


class AttemptLimiter:
    """In-memory login throttle for one agent-api process (on-prem, single instance).

    `try_acquire` checks and reserves an attempt atomically, so a parallel burst cannot
    slip past the limit while slow password hashing runs. A successful login releases
    the attempt and clears that email's history.
    """

    def __init__(
        self,
        per_key: int,
        global_max: int,
        window_s: float,
        max_keys: int = MAX_TRACKED_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.per_key, self.global_max, self.window_s = per_key, global_max, window_s
        self.max_keys = max_keys
        self._clock = clock
        self._by_key: dict[str, deque[float]] = {}
        self._global: deque[float] = deque()
        self._lock = Lock()

    def _prune(self, q: deque[float], now: float) -> None:
        while q and now - q[0] > self.window_s:
            q.popleft()

    def _evict_if_full(self, now: float) -> None:
        if len(self._by_key) < self.max_keys:
            return
        for key in [k for k, q in self._by_key.items() if not q or now - q[-1] > self.window_s]:
            del self._by_key[key]
        while len(self._by_key) >= self.max_keys:
            del self._by_key[next(iter(self._by_key))]  # oldest inserted

    def try_acquire(self, key: str) -> bool:
        with self._lock:
            now = self._clock()
            self._prune(self._global, now)
            q = self._by_key.get(key)
            if q is not None:
                self._prune(q, now)
            if len(self._global) >= self.global_max or (q and len(q) >= self.per_key):
                return False
            if q is None:
                self._evict_if_full(now)
                q = self._by_key.setdefault(key, deque())
            q.append(now)
            self._global.append(now)
            return True

    def release(self, key: str) -> None:
        with self._lock:
            self._by_key.pop(key, None)
            if self._global:
                self._global.pop()

    def reset_all(self) -> None:
        with self._lock:
            self._by_key.clear()
            self._global.clear()


limiter = AttemptLimiter(MAX_ATTEMPTS_PER_EMAIL, MAX_ATTEMPTS_GLOBAL, ATTEMPT_WINDOW_S)


class VerifyRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class VerifiedUser(BaseModel):
    id: int
    email: str
    display_name: str
    role: Role = Field(description="named in the running ROLE_MODEL")
    capabilities: list[roles.Capability] = Field(description="what the role may do (roles.py)")
    scoped: bool = Field(description="limited to its assigned suppliers (PLANNER_SCOPING=on)")


def _verified(user: users.AuthenticatedUser, settings: SettingsDep) -> VerifiedUser:
    named = as_model(user, settings)
    return VerifiedUser(
        id=named.id,
        email=named.email,
        display_name=named.display_name,
        role=named.role,
        capabilities=sorted(roles.capabilities(named.role)),
        scoped=roles.is_scoped(named.role, settings.planner_scoping == "on"),
    )


def _audit_failure(session: Session, email: str, action: str) -> None:
    """Audit by user id only; the attempted email is never stored or logged."""
    user_id = users.find_user_id(session, email)
    audit.record(
        session,
        actor="anonymous",
        action=action,
        entity_type="user",
        entity_id=str(user_id) if user_id is not None else "unknown",
    )
    session.commit()  # the HTTPException below would otherwise roll this back


@router.post("/verify", response_model=VerifiedUser)
def verify(body: VerifyRequest, session: SessionDep, settings: SettingsDep) -> VerifiedUser:
    key = users.normalise_email(body.email)
    if not limiter.try_acquire(key):
        _audit_failure(session, key, "user.login_throttled")
        log.warning("login throttled")
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many failed attempts")
    user = users.verify_credentials(session, body.email, body.password)
    if user is None:
        _audit_failure(session, key, "user.login_failed")
        log.info("login failed")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials")
    limiter.release(key)
    audit.record(
        session,
        actor=f"user:{user.id}",
        action="user.login",
        entity_type="user",
        entity_id=str(user.id),
    )
    return _verified(user, settings)


class GoogleUserRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


@router.post("/verify-google-user", response_model=VerifiedUser)
def verify_google_user(
    body: GoogleUserRequest, session: SessionDep, settings: SettingsDep
) -> VerifiedUser:
    """Sign-in with Google: the web app has checked Google's verified email (and the allowed
    domains); this only maps it to an ACTIVE account the admin created. No account is ever
    created here, and an unknown or deactivated email gets the same 401 as a wrong password."""
    user = users.get_active_user_by_email(session, body.email)
    if user is None:
        _audit_failure(session, body.email, "user.login_failed")
        log.info("google login refused")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials")
    audit.record(
        session,
        actor=f"user:{user.id}",
        action="user.login",
        entity_type="user",
        entity_id=str(user.id),
        details={"method": "google"},
    )
    return _verified(user, settings)


@router.get("/users/{user_id}", response_model=VerifiedUser)
def active_user(user_id: int, session: SessionDep, settings: SettingsDep) -> VerifiedUser:
    """Current role of an active user; 404 if missing or deactivated. Called by the web app
    on every page so role changes and deactivation apply immediately, not at token expiry."""
    user = users.get_active_user(session, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no active user")
    return _verified(user, settings)
