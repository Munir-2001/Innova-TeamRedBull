"""Admin API (#12): which suppliers (or buyer codes) each user is assigned, for planner scoping.

- `GET /ui/admin/assignments`: every active user with its role (running model), whether the role
  is scoped, its supplier accounts and buyer codes; the package's supplier accounts and buyer
  codes to choose from; and the two settings (`role_model`, `scoping`).
- `PUT /ui/admin/assignments/{user_id}`: replace that user's suppliers and buyer codes. One
  append-only audit row with the counts (no account list in the log).

Both need the caller (`X-User-Id`) to have `manage_users` (401 without the header, 403 without
the capability). Assignments are stored whatever `PLANNER_SCOPING` says; they filter only when
it is `on`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import audit, planners, roles
from innova_agent.api.access import SettingsDep, UserDep, as_model
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep
from innova_agent.api.events_schemas import Out
from innova_agent.models import User
from innova_agent.users import AuthenticatedUser

router = APIRouter(tags=["admin"], dependencies=[Depends(require_internal_token)])

SUPPLIER_PATTERN = r"^\d{8}$"
BUYER_CODE_PATTERN = r"^[A-Za-z0-9]{1,20}$"
MAX_SUPPLIERS = 5000
MAX_BUYER_CODES = 200


def admin(user: UserDep) -> AuthenticatedUser:
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "needs the user")
    if not roles.can(user.role, roles.Capability.MANAGE_USERS):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "needs manage_users")
    return user


AdminDep = Annotated[AuthenticatedUser, Depends(admin)]


class AssignedUser(Out):
    id: int
    display_name: str
    email: str
    role: str
    scoped: bool = Field(description="the role is limited to its suppliers when scoping is on")
    suppliers: tuple[str, ...]
    buyer_codes: tuple[str, ...]


class AssignmentsResponse(Out):
    role_model: roles.RoleModel
    scoping: bool
    users: tuple[AssignedUser, ...]
    supplier_accounts: tuple[str, ...]
    buyer_codes: tuple[str, ...]


class AssignmentRequest(Out):
    suppliers: list[Annotated[str, Field(pattern=SUPPLIER_PATTERN)]] = Field(
        default_factory=list, max_length=MAX_SUPPLIERS
    )
    buyer_codes: list[Annotated[str, Field(pattern=BUYER_CODE_PATTERN)]] = Field(
        default_factory=list, max_length=MAX_BUYER_CODES
    )


def _assigned(user: AuthenticatedUser, session: SessionDep) -> AssignedUser:
    suppliers, codes = planners.assignment(session, user.id)
    return AssignedUser(
        id=user.id,
        display_name=user.display_name,
        email=user.email,
        role=user.role.value,
        scoped=user.role in roles.SCOPED_ROLES,
        suppliers=tuple(sorted(suppliers)),
        buyer_codes=tuple(sorted(codes)),
    )


def _active_users(session: SessionDep, settings: SettingsDep) -> list[AuthenticatedUser]:
    rows = session.scalars(select(User).where(User.is_active).order_by(User.display_name, User.id))
    return [
        as_model(
            AuthenticatedUser(id=u.id, email=u.email, display_name=u.display_name, role=u.role),
            settings,
        )
        for u in rows
    ]


@router.get("/ui/admin/assignments", response_model=AssignmentsResponse)
def assignments(
    _: AdminDep, session: SessionDep, settings: SettingsDep, data: DataDep
) -> AssignmentsResponse:
    try:
        users = tuple(_assigned(u, session) for u in _active_users(session, settings))
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return AssignmentsResponse(
        role_model=settings.role_model,
        scoping=settings.planner_scoping == "on",
        users=users,
        supplier_accounts=data.supplier_accounts(),
        buyer_codes=data.buyer_codes(),
    )


@router.put("/ui/admin/assignments/{user_id}", response_model=AssignedUser)
def set_assignments(
    user_id: int,
    body: AssignmentRequest,
    caller: AdminDep,
    session: SessionDep,
    settings: SettingsDep,
    data: DataDep,
) -> AssignedUser:
    unknown = set(body.suppliers) - set(data.supplier_accounts())
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{len(unknown)} unknown supplier accounts"
        )
    try:
        target = next((u for u in _active_users(session, settings) if u.id == user_id), None)
        if target is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no active user")
        planners.set_assignment(
            session,
            user_id,
            suppliers=frozenset(body.suppliers),
            buyer_codes=frozenset(c.upper() for c in body.buyer_codes),
        )
        audit.record(
            session,
            actor=f"user:{caller.id}",
            action="planner_assignment.update",
            entity_type="user",
            entity_id=str(user_id),
            details={"suppliers": len(set(body.suppliers)), "buyer_codes": len(body.buyer_codes)},
        )
        return _assigned(target, session)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
