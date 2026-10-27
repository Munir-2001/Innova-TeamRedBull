"""follow_up.eml_path: where the approved follow-up was exported (v1 sends nothing)

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("follow_up", sa.Column("eml_path", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("follow_up", "eml_path")
