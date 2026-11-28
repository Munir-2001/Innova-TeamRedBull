"""connections: the ERP database and Gmail, configured by an admin (secrets encrypted)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-28

- `connections`: one row per kind (`erp_db`, `gmail`). `config` holds the non-secret settings
  (host, port, schedule, client id, the connected account, the last sync); `secret` holds the
  Fernet token of the secrets (ERP password, OAuth client secret, refresh token), encrypted with
  CONNECTIONS_KEY, which never reaches the database. `last_error_class` is an error class or
  code only, never a message (a driver message can name a host or a user).
- `connection_oauth_state`: one pending Google consent per row, keyed by the SHA-256 of the
  `state` value, bound to the admin who started it, with the PKCE verifier encrypted; single use
  (deleted by the callback) and short-lived (`expires_at`).

`innova_app` (0004's default privileges would give it SELECT/INSERT/UPDATE/DELETE) gets exactly
what the API needs: SELECT/INSERT/UPDATE on `connections` (a disconnect clears the secret, it
never deletes the row) and SELECT/INSERT/DELETE on `connection_oauth_state`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "innova_app"


def upgrade() -> None:
    op.create_table(
        "connections",
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("config", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("secret", sa.LargeBinary, nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="not_configured"),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_class", sa.String(80), nullable=True),
        sa.Column("updated_by", sa.String(100), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("kind IN ('erp_db', 'gmail')", name="connections_kind"),
    )
    op.create_table(
        "connection_oauth_state",
        sa.Column("state_hash", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("verifier", sa.LargeBinary, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(f"REVOKE ALL ON connections FROM {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON connections TO {APP_ROLE}")
    op.execute(f"REVOKE ALL ON connection_oauth_state FROM {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, DELETE ON connection_oauth_state TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("connection_oauth_state")
    op.drop_table("connections")
