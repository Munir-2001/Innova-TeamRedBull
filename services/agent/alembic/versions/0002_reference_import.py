"""reference tables loaded by `innova-agent import`, import log, planner assignments

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "supplier_ref",
        sa.Column("account", sa.String(20), primary_key=True),
        sa.Column("supplier_group", sa.String(10), nullable=False),
    )
    op.create_table(
        "po_line_ref",
        # key = a-s-n-r; order_code is display-only (not unique in the export)
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("a", sa.String(4), nullable=False),
        sa.Column("s", sa.String(10), nullable=False),
        sa.Column("n", sa.String(20), nullable=False),
        sa.Column("r", sa.String(10), nullable=False),
        sa.Column("order_code", sa.String(40), nullable=False),
        sa.Column("supplier", sa.String(20), sa.ForeignKey("supplier_ref.account"), nullable=False),
        sa.Column("item", sa.String(60), nullable=False),
        sa.Column("d_order", sa.Date, nullable=False),
        sa.Column("need_date", sa.Date, nullable=True),
    )
    op.create_index("po_line_ref_supplier", "po_line_ref", ["supplier"])
    op.create_table(
        "model_score",
        sa.Column("key", sa.String(60), sa.ForeignKey("po_line_ref.key"), primary_key=True),
        sa.Column("p_late_order_time", sa.Float, nullable=False),
    )
    op.create_table(
        "import_run",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("counts", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text, nullable=True),
    )
    # Empty by default: the ERP export has no planner field (open question, see decisions).
    op.create_table(
        "planner_assignment",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("scope_kind", sa.String(20), nullable=False),  # 'supplier' | 'item_group'
        sa.Column("scope_value", sa.String(60), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.UniqueConstraint("scope_kind", "scope_value", name="planner_assignment_scope"),
        sa.CheckConstraint(
            "scope_kind IN ('supplier', 'item_group')", name="planner_assignment_kind"
        ),
    )


def downgrade() -> None:
    op.drop_table("planner_assignment")
    op.drop_table("import_run")
    op.drop_table("model_score")
    op.drop_index("po_line_ref_supplier", table_name="po_line_ref")
    op.drop_table("po_line_ref")
    op.drop_table("supplier_ref")
