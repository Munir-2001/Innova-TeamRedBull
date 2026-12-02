"""Admin API (#12): which suppliers (or buyer codes) each user is assigned, for planner scoping.

- `GET /ui/admin/assignments`: every active user with its role (running model), whether the role
  is scoped, its supplier accounts and buyer codes; the package's supplier accounts and buyer
  codes to choose from; and the two settings (`role_model`, `scoping`). Without a data package
  (a fresh install before the first ERP export) the users still come back, with empty choice
  lists, so the admin can reach Settings > Connections and create that first package.
- `PUT /ui/admin/assignments/{user_id}`: replace that user's suppliers and buyer codes. One
  append-only audit row with the counts (no account list in the log).
- `PUT /ui/admin/users/{user_id}/role`: change that user's role to one of the running model's
  roles (stored in the v2 names). One append-only audit row with the old and the new role. An
  admin cannot change their own role (409): the caller stays admin, so the app never loses
  its last admin.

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
from innova_agent.api import events as events_api
from innova_agent.api.access import SettingsDep, UserDep, as_model
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep
from innova_agent.api.events_schemas import Out
from innova_agent.models import Role, User
from innova_agent.users import AuthenticatedUser
from steps.shared.data.contract_data import ContractData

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


class RoleRequest(Out):
    role: Role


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


def optional_data(settings: SettingsDep) -> ContractData | None:
    """The data package, or None when there is none yet (get_data's 503): the users list must
    not depend on it."""
    try:
        return events_api.get_data(settings)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            return None
        raise


@router.get("/ui/admin/assignments", response_model=AssignmentsResponse)
def assignments(
    _: AdminDep,
    session: SessionDep,
    settings: SettingsDep,
    data: Annotated[ContractData | None, Depends(optional_data)],
) -> AssignmentsResponse:
    try:
        users = tuple(_assigned(u, session) for u in _active_users(session, settings))
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    supplier_accounts: tuple[str, ...] = ()
    buyer_codes: tuple[str, ...] = ()
    if data is not None:
        with events_api.lock():  # the package's DuckDB connection is not shared between threads
            supplier_accounts, buyer_codes = data.supplier_accounts(), data.buyer_codes()
    return AssignmentsResponse(
        role_model=settings.role_model,
        scoping=settings.planner_scoping == "on",
        users=users,
        supplier_accounts=supplier_accounts,
        buyer_codes=buyer_codes,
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
    with events_api.lock():
        known = set(data.supplier_accounts())
    unknown = set(body.suppliers) - known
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


@router.put("/ui/admin/users/{user_id}/role", response_model=AssignedUser)
def set_role(
    user_id: int, body: RoleRequest, caller: AdminDep, session: SessionDep, settings: SettingsDep
) -> AssignedUser:
    """Change one active user's role (admin). The role must belong to the running model
    (`ROLE_MODEL`): 422 otherwise. 409 on the caller's own role."""
    if body.role not in roles.MODEL_ROLES[settings.role_model]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not a role of this model")
    if user_id == caller.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "an admin cannot change their own role")
    try:
        row = session.get(User, user_id)
        if row is None or not row.is_active:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no active user")
        before = roles.stored_role(row.role)
        after = roles.stored_role(body.role)
        if after != before:
            row.role = after
            session.flush()
            audit.record(
                session,
                actor=f"user:{caller.id}",
                action="user.role_change",
                entity_type="user",
                entity_id=str(user_id),
                details={"from": before.value, "to": after.value},
            )
        target = as_model(
            AuthenticatedUser(
                id=row.id, email=row.email, display_name=row.display_name, role=row.role
            ),
            settings,
        )
        return _assigned(target, session)
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
