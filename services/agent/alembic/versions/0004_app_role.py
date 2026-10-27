"""app role: the API and worker connect as `innova_app`, which may only SELECT/INSERT the audit log

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-27

The migration role owns every table. `innova_app` gets normal read/write on operational tables
but only SELECT and INSERT on `audit_log`, so UPDATE/DELETE/TRUNCATE/ALTER fail with a privilege
error even before the append-only trigger runs. Its password comes from APP_DB_PASSWORD (set via
a quoted literal, never pasted into SQL); without it the role exists but cannot log in.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "innova_app"
OPERATIONAL = (
    "users",
    "jobs",
    "supplier_ref",
    "po_line_ref",
    "model_score",
    "import_run",
    "planner_assignment",
    "follow_up",
)


def upgrade() -> None:
    op.execute(
        f"""DO $$ BEGIN
              IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN;
              END IF;
            END $$"""
    )
    password = os.environ.get("APP_DB_PASSWORD", "")
    if password:
        bind = op.get_bind()
        bind.execute(sa.text("SELECT set_config('innova.app_pw', :pw, true)"), {"pw": password})
        op.execute(
            f"DO $$ BEGIN EXECUTE format('ALTER ROLE {APP_ROLE} LOGIN PASSWORD %L', "
            "current_setting('innova.app_pw')); END $$"
        )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    for table in OPERATIONAL:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")
    op.execute(f"REVOKE ALL ON audit_log FROM {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON audit_log TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON alembic_version TO {APP_ROLE}")
    # Tables created by later migrations get the same read/write grant by default; any new
    # append-only table must REVOKE UPDATE/DELETE explicitly, as audit_log does above.
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}"
    )


def downgrade() -> None:
    # The role is cluster-wide (shared by the dev and test databases), so it is not dropped.
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLE}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE USAGE, SELECT ON SEQUENCES FROM {APP_ROLE}"
    )
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}")
