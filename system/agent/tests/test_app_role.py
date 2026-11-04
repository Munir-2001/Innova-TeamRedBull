"""Security: the app's DB role may only INSERT/SELECT the audit log; the owner role migrates."""

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from innova_agent import db

pytestmark = pytest.mark.db


def _as_app(sql: str) -> None:
    with db.get_engine().begin() as conn:
        conn.execute(text("SET LOCAL ROLE innova_app"))
        conn.execute(text(sql))


def test_app_role_can_insert_and_read_the_audit_log(migrated_db: str) -> None:
    _as_app(
        "INSERT INTO audit_log (actor, action, entity_type, entity_id, details) "
        "VALUES ('test', 'role.check', 'test', 'app-role', '{}')"
    )
    _as_app("SELECT count(*) FROM audit_log")


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_log SET actor = 'x' WHERE entity_id = 'app-role'",
        "DELETE FROM audit_log WHERE entity_id = 'app-role'",
        "TRUNCATE audit_log",
        "ALTER TABLE audit_log ADD COLUMN sneaky text",
        "DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log",
    ],
)
def test_app_role_cannot_change_or_remove_audit_entries(migrated_db: str, sql: str) -> None:
    with pytest.raises(ProgrammingError) as err:
        _as_app(sql)
    assert isinstance(err.value.orig, psycopg.errors.InsufficientPrivilege)


def test_app_role_works_on_operational_tables(migrated_db: str) -> None:
    _as_app("SELECT count(*) FROM follow_up")
    _as_app("UPDATE follow_up SET status = status WHERE false")
    _as_app("SELECT count(*) FROM users")
