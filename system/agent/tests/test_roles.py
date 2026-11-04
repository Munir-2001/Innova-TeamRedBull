"""Role models (#12): the role x capability table, the names of each model, and migration 0006
(planner -> buyer, controller -> mrp_controller and back, no user lost)."""

import os

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text

from alembic import command
from innova_agent import roles
from innova_agent.models import Role
from innova_agent.roles import Capability as C
from tests.conftest import AGENT_ROOT

ACT, APPROVE, RESET, EXPORT, USERS, CUSTOMERS = (
    C.ACT_ON_EVENTS,
    C.APPROVE_DRAFTS,
    C.RESET_DEMO,
    C.EXPORT,
    C.MANAGE_USERS,
    C.VIEW_CUSTOMERS,
)

# role: act, approve, reset, export, manage_users, view_customers
TABLE: dict[Role, tuple[bool, bool, bool, bool, bool, bool]] = {
    Role.PLANNER: (True, True, True, True, False, True),
    Role.CONTROLLER: (False, False, False, True, False, True),
    Role.ADMIN: (True, True, True, True, True, True),
    Role.BUYER: (True, True, True, True, False, True),
    Role.MRP_CONTROLLER: (True, True, True, True, False, True),
    Role.SALES: (False, False, False, True, False, True),
}
ORDER = (ACT, APPROVE, RESET, EXPORT, USERS, CUSTOMERS)


@pytest.mark.parametrize(("role", "row"), list(TABLE.items()))
def test_role_capability_table(role: Role, row: tuple[bool, ...]) -> None:
    for capability, expected in zip(ORDER, row, strict=True):
        assert roles.can(role, capability) is expected, (role, capability)
    assert roles.capabilities(role) == {c for c, ok in zip(ORDER, row, strict=True) if ok}


def test_every_role_and_capability_is_in_the_table() -> None:
    assert set(roles.PERMISSIONS) == set(Role) == set(TABLE)
    assert set(ORDER) == set(C)


@pytest.mark.parametrize(
    ("stored", "legacy", "v2"),
    [
        (Role.BUYER, Role.PLANNER, Role.BUYER),
        (Role.MRP_CONTROLLER, Role.CONTROLLER, Role.MRP_CONTROLLER),
        (Role.SALES, Role.CONTROLLER, Role.SALES),  # read-only in both
        (Role.ADMIN, Role.ADMIN, Role.ADMIN),
        (Role.PLANNER, Role.PLANNER, Role.BUYER),  # a row not migrated yet
        (Role.CONTROLLER, Role.CONTROLLER, Role.MRP_CONTROLLER),
    ],
)
def test_effective_role_per_model(stored: Role, legacy: Role, v2: Role) -> None:
    assert roles.effective_role(stored, "legacy") is legacy
    assert roles.effective_role(stored, "v2") is v2
    assert roles.effective_role(stored, "legacy") in roles.MODEL_ROLES["legacy"]
    assert roles.effective_role(stored, "v2") in roles.MODEL_ROLES["v2"]


def test_legacy_names_are_stored_as_v2() -> None:
    assert roles.stored_role(Role.PLANNER) is Role.BUYER
    assert roles.stored_role(Role.CONTROLLER) is Role.MRP_CONTROLLER
    for role in (Role.ADMIN, Role.BUYER, Role.MRP_CONTROLLER, Role.SALES):
        assert roles.stored_role(role) is role


@pytest.mark.parametrize(
    ("role", "on", "scoped"),
    [
        (Role.BUYER, True, True),
        (Role.PLANNER, True, True),
        (Role.MRP_CONTROLLER, True, False),
        (Role.SALES, True, False),
        (Role.ADMIN, True, False),
        (Role.BUYER, False, False),
    ],
)
def test_only_buyers_are_scoped_and_only_when_on(role: Role, on: bool, scoped: bool) -> None:
    assert roles.is_scoped(role, on) is scoped


def _alembic() -> Config:
    cfg = Config(str(AGENT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(AGENT_ROOT / "alembic"))
    return cfg


def _users(url: str) -> list[tuple[str, str]]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT email, role::text FROM users ORDER BY email")).all()
        return [(str(r[0]), str(r[1])) for r in rows]
    finally:
        engine.dispose()


def _run(url: str, sql: str, **params: object) -> None:
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(sql), params)
    finally:
        engine.dispose()


def test_migration_0006_maps_roles_both_ways_without_losing_users(clean_db: str) -> None:
    url = os.environ["TEST_DATABASE_URL"]
    cfg = _alembic()
    try:
        command.downgrade(cfg, "0005")
        for i, role in enumerate(("planner", "controller", "admin")):
            _run(
                url,
                "INSERT INTO users (email, display_name, role, password_hash) "
                "VALUES (:e, 'x', :r, 'h')",
                e=f"m{i}@t.example",
                r=role,
            )
        _run(
            url,
            "INSERT INTO planner_assignment (scope_kind, scope_value, user_id) "
            "SELECT 'supplier', '19010001', id FROM users WHERE email = 'm0@t.example'",
        )
        command.upgrade(cfg, "0006")
        assert _users(url) == [
            ("m0@t.example", "buyer"),
            ("m1@t.example", "mrp_controller"),
            ("m2@t.example", "admin"),
        ]
        # 0006 allows a shared supplier, buyer codes and the sales role
        _run(
            url,
            "INSERT INTO users (email, display_name, role, password_hash) "
            "VALUES ('m3@t.example', 'x', 'sales', 'h')",
        )
        _run(
            url,
            "INSERT INTO planner_assignment (scope_kind, scope_value, user_id) "
            "SELECT k, v, id FROM users, (VALUES ('supplier', '19010001'), ('buyer_code', '128')) "
            "AS t(k, v) WHERE email = 'm1@t.example'",
        )
        command.downgrade(cfg, "0005")
        assert _users(url) == [
            ("m0@t.example", "planner"),
            ("m1@t.example", "controller"),
            ("m2@t.example", "admin"),
            ("m3@t.example", "controller"),
        ]
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                kept = conn.execute(
                    text("SELECT scope_kind, scope_value FROM planner_assignment")
                ).all()
        finally:
            engine.dispose()
        assert [tuple(r) for r in kept] == [("supplier", "19010001")]  # the first user kept it
    finally:
        command.upgrade(cfg, "head")
    assert len(_users(url)) == 4
