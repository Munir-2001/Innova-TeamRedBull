"""follow_up: engine candidates and their approval lifecycle (no sending in v1)

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = "('to_approve', 'approved', 'rejected', 'sent', 'superseded')"


def upgrade() -> None:
    op.create_table(
        "follow_up",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("key", sa.String(60), sa.ForeignKey("po_line_ref.key"), nullable=False),
        sa.Column("supplier", sa.String(20), nullable=False),
        sa.Column("trigger", sa.String(40), nullable=False),
        sa.Column("stage", sa.String(30), nullable=False, server_default="first"),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("fired_on", sa.Date, nullable=False),
        sa.Column("as_of", sa.Date, nullable=False),
        sa.Column("priority", sa.Float, nullable=False),
        sa.Column("thread_id", sa.String(200), nullable=True),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="to_approve"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(100), nullable=True),
        sa.Column("reject_reason", sa.Text, nullable=True),
        sa.CheckConstraint(f"status IN {STATUSES}", name="follow_up_status"),
    )
    # Spec guard: one open follow-up per PO line.
    op.create_index(
        "follow_up_one_open_per_line",
        "follow_up",
        ["key"],
        unique=True,
        postgresql_where=sa.text("status IN ('to_approve', 'approved')"),
    )
    op.create_index("follow_up_status_as_of", "follow_up", ["status", "as_of"])


def downgrade() -> None:
    op.drop_index("follow_up_status_as_of", table_name="follow_up")
    op.drop_index("follow_up_one_open_per_line", table_name="follow_up")
    op.drop_table("follow_up")
