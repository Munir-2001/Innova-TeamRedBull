"""Roles and what each may do: the one permission table of the app (API and web).

Two vocabularies, chosen by the setting `ROLE_MODEL`:

- `legacy` (default): planner, controller, admin, as before (controllers read, planners act).
- `v2` (CLAUDE.md): buyer, mrp_controller (acts, sees every supplier), sales (read-only,
  customer impact), admin.

Storage always uses the v2 names (migration 0006 maps planner -> buyer, controller ->
mrp_controller); `effective_role` turns a stored role into the vocabulary of the running model,
so a legacy install looks and behaves exactly as before (a stored `sales` reads as a legacy
controller: read-only). The web receives the effective role and its capabilities from
`/auth/verify` and `/auth/users/{id}` and checks capabilities, never role names, for actions.
"""

from enum import StrEnum
from typing import Literal

from innova_agent.models import Role

RoleModel = Literal["legacy", "v2"]


class Capability(StrEnum):
    ACT_ON_EVENTS = "act_on_events"  # log a decision on a delay event, use the supplier draft
    APPROVE_DRAFTS = "approve_drafts"  # approve / edit / reject / undo a follow-up
    RESET_DEMO = "reset_demo"  # the demo reset marker
    EXPORT = "export"  # CSV / PDF exports
    MANAGE_USERS = "manage_users"  # settings, users, supplier assignments
    VIEW_CUSTOMERS = "view_customers"  # customer impact (customer lines, deliveries at risk)


ALL = frozenset(Capability)
_ACTOR = frozenset(
    {
        Capability.ACT_ON_EVENTS,
        Capability.APPROVE_DRAFTS,
        Capability.RESET_DEMO,
        Capability.EXPORT,
        Capability.VIEW_CUSTOMERS,
    }
)
_READER = frozenset({Capability.EXPORT, Capability.VIEW_CUSTOMERS})

# role -> capabilities. Legacy rows reproduce the app before the setting existed.
PERMISSIONS: dict[Role, frozenset[Capability]] = {
    Role.PLANNER: _ACTOR,
    Role.CONTROLLER: _READER,
    Role.ADMIN: ALL,
    Role.BUYER: _ACTOR,
    Role.MRP_CONTROLLER: _ACTOR,
    Role.SALES: _READER,
}

MODEL_ROLES: dict[RoleModel, tuple[Role, ...]] = {
    "legacy": (Role.PLANNER, Role.CONTROLLER, Role.ADMIN),
    "v2": (Role.BUYER, Role.MRP_CONTROLLER, Role.SALES, Role.ADMIN),
}

# The roles limited to their assigned suppliers when PLANNER_SCOPING=on; every other role sees all.
SCOPED_ROLES = frozenset({Role.PLANNER, Role.BUYER})

TO_STORED: dict[Role, Role] = {Role.PLANNER: Role.BUYER, Role.CONTROLLER: Role.MRP_CONTROLLER}
TO_LEGACY: dict[Role, Role] = {
    Role.BUYER: Role.PLANNER,
    Role.MRP_CONTROLLER: Role.CONTROLLER,
    Role.SALES: Role.CONTROLLER,
}


def stored_role(role: Role) -> Role:
    """The name kept in the database (v2) for a role of either vocabulary."""
    return TO_STORED.get(role, role)


def effective_role(stored: Role, model: RoleModel) -> Role:
    """The role as the running model names it (see the module doc)."""
    if model == "legacy":
        return TO_LEGACY.get(stored, stored)
    return TO_STORED.get(stored, stored)


def capabilities(role: Role) -> frozenset[Capability]:
    return PERMISSIONS[role]


def can(role: Role, capability: Capability) -> bool:
    return capability in PERMISSIONS[role]


def is_scoped(role: Role, scoping_on: bool) -> bool:
    return scoping_on and role in SCOPED_ROLES
