"""Who is asking, what they may do and what they may see (#12 role model and planner scoping).

The web sends the signed-in user's id as `X-User-Id` next to the internal token (server-side
only; the browser never talks to the agent). Without the header the caller is an internal tool
(tests, scripts, the CLI): no capability check, and no scope while `PLANNER_SCOPING=off`. With
`PLANNER_SCOPING=on` the scoped endpoints require the header (401 without it).

- `current_user`: the active user of the header, its role named in the running `ROLE_MODEL`
  (401 for a malformed, unknown or deactivated id; 503 when the database is down).
- `require(capability)`: 403 when the header's user lacks the capability.
- `user_scope`: the user's `Scope` when scoping is on and the role is scoped, else None (all).
  The user is only looked up when scoping is on, so reads keep working without the database.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from innova_agent import planners, roles, users
from innova_agent.api.deps import SessionDep
from innova_agent.config import Settings, get_settings
from innova_agent.scoping import Scope
from innova_agent.users import AuthenticatedUser
from steps.shared.data.base import ChainData

SettingsDep = Annotated[Settings, Depends(get_settings)]
UserIdHeader = Annotated[str | None, Header()]
MAX_ID_DIGITS = 12


def as_model(user: AuthenticatedUser, settings: Settings) -> AuthenticatedUser:
    """The user with its role named in the running role model."""
    return AuthenticatedUser(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=roles.effective_role(user.role, settings.role_model),
    )


def user_of(
    session: Session, settings: Settings, x_user_id: str | None
) -> AuthenticatedUser | None:
    """The active user of the header; None without the header."""
    if x_user_id is None:
        return None
    if not x_user_id.isdigit() or len(x_user_id) > MAX_ID_DIGITS:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown user")
    try:
        user = users.get_active_user(session, int(x_user_id))
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown user")
    return as_model(user, settings)


def current_user(
    session: SessionDep, settings: SettingsDep, x_user_id: UserIdHeader = None
) -> AuthenticatedUser | None:
    return user_of(session, settings, x_user_id)


UserDep = Annotated[AuthenticatedUser | None, Depends(current_user)]


def require(capability: roles.Capability) -> Callable[[AuthenticatedUser | None], None]:
    """A dependency: 403 when the caller (if named) lacks `capability`."""

    def check(user: UserDep) -> None:
        if user is not None and not roles.can(user.role, capability):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"needs {capability.value}")

    return check


def user_scope(
    session: Session, settings: Settings, data: ChainData, x_user_id: str | None
) -> Scope | None:
    """The caller's scope (see the module doc)."""
    if settings.planner_scoping != "on":
        return None
    user = user_of(session, settings, x_user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "planner scoping needs the user")
    if not roles.is_scoped(user.role, scoping_on=True):
        return None
    try:
        suppliers, codes = planners.assignment(session, user.id)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return Scope.of(data, suppliers, codes)
