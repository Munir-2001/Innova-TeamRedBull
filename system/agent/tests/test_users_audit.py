"""Users, credential checks and the append-only audit log (needs Postgres)."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from innova_agent import audit, users
from innova_agent.db import get_engine, session_scope
from innova_agent.models import AuditLog, Role

pytestmark = pytest.mark.db
PASSWORD = "correct horse battery"


def _make_user(email: str = "Planner@Innova.example", role: Role = Role.PLANNER) -> int:
    with session_scope() as s:
        return users.create_user(
            s, email=email, display_name="Test Planner", role=role, password=PASSWORD, actor="test"
        ).id


def test_create_user_hashes_password_and_audits(clean_db: str) -> None:
    user_id = _make_user()
    with session_scope() as s:
        row = s.execute(
            text("SELECT email, password_hash FROM users WHERE id=:i"), {"i": user_id}
        ).one()
        assert row.email == "planner@innova.example"
        assert row.password_hash.startswith("$argon2id$")
        entries = s.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == str(user_id), AuditLog.action == "user.create"
            )
        ).all()
        # stored under the v2 name (migration 0006); ROLE_MODEL=legacy reads it back as planner
        assert len(entries) == 1 and entries[0].details == {"role": "buyer"}


@pytest.mark.parametrize(
    ("email", "password", "message"),
    [("x@innova.example", "short", "at least"), ("not-an-email", PASSWORD, "not valid")],
)
def test_create_user_validates_input(
    clean_db: str, email: str, password: str, message: str
) -> None:
    with session_scope() as s, pytest.raises(ValueError, match=message):
        users.create_user(
            s, email=email, display_name="X", role=Role.ADMIN, password=password, actor="test"
        )


def test_create_user_rejects_duplicates(clean_db: str) -> None:
    _make_user()
    with pytest.raises(ValueError, match="already exists"):
        _make_user("planner@innova.example")


def test_verify_credentials(clean_db: str) -> None:
    _make_user(role=Role.CONTROLLER)
    with session_scope() as s:
        ok = users.verify_credentials(s, " PLANNER@innova.example ", PASSWORD)
        # the stored (v2) name; the API names it in the running role model (test_roles.py)
        assert ok is not None and ok.role is Role.MRP_CONTROLLER
        assert users.verify_credentials(s, "planner@innova.example", "wrong password!") is None
        assert users.verify_credentials(s, "nobody@innova.example", PASSWORD) is None


def test_inactive_user_cannot_log_in(clean_db: str) -> None:
    user_id = _make_user()
    with session_scope() as s:
        s.execute(text("UPDATE users SET is_active=false WHERE id=:i"), {"i": user_id})
    with session_scope() as s:
        assert users.verify_credentials(s, "planner@innova.example", PASSWORD) is None


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action='tampered' WHERE id=:i",
        "DELETE FROM audit_log WHERE id=:i",
        "TRUNCATE audit_log",
    ],
)
def test_audit_log_is_append_only(clean_db: str, statement: str) -> None:
    with session_scope() as s:
        entry_id = audit.record(
            s, actor="test", action="probe", entity_type="test", entity_id="append-only"
        ).id
    with pytest.raises(DBAPIError, match="append-only"), get_engine().begin() as conn:
        conn.execute(text(statement), {"i": entry_id})
    with session_scope() as s:
        assert s.get(AuditLog, entry_id) is not None
