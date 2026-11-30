"""confirmed_promise: what a supplier confirmed per PO line, recorded by the app or a planner

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30

One row per PO line per action on an order confirmation (`steps/s03_po_line/confirmed_promise.py`).
Append-only: an undo or a new record is a new row, never an update. The rows of one action share
`action_id`; a document's state is its newest action (`state` confirmed / ignored / undone).
`source` says who recorded it: `auto` (a matched confirmation, CONFIRMATIONS_AUTO_RECORD) or
`planner`. Our own table: nothing here is written back to the ERP or Cyberplan, and no MRP date
is changed. `sim_id` keeps the actions of a simulation apart (null outside one).

`innova_app` gets SELECT and INSERT only; a trigger rejects UPDATE and DELETE for every role.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "innova_app"


def upgrade() -> None:
    op.create_table(
        "confirmed_promise",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("action_id", sa.String(36), nullable=False),
        sa.Column("doc_id", sa.String(200), nullable=False),
        sa.Column("email_id", sa.String(200), nullable=False),
        sa.Column("doc_index", sa.Integer, nullable=False),
        sa.Column("sent_date", sa.Date, nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("a", sa.String(20), nullable=True),
        sa.Column("s", sa.String(20), nullable=True),
        sa.Column("n", sa.String(20), nullable=True),
        sa.Column("r", sa.String(20), nullable=True),
        sa.Column("line_no", sa.Integer, nullable=True),
        sa.Column("confirmed_qty", sa.Float, nullable=True),
        sa.Column("confirmed_date", sa.Date, nullable=True),
        sa.Column("date_kind", sa.String(20), nullable=True),
        sa.Column("deliveries", sa.Integer, nullable=True),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("check_version", sa.String(40), nullable=False),
        sa.Column("reading_version", sa.String(200), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("sim_id", sa.String(64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "state IN ('confirmed', 'ignored', 'undone')", name="confirmed_promise_state"
        ),
        sa.CheckConstraint("source IN ('auto', 'planner')", name="confirmed_promise_source"),
    )
    op.create_index("ix_confirmed_promise_doc", "confirmed_promise", ["doc_id", "id"])
    op.create_index("ix_confirmed_promise_line", "confirmed_promise", ["a", "s", "n", "r"])
    op.execute(
        """
        CREATE FUNCTION confirmed_promise_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'confirmed_promise is append-only (% rejected)', TG_OP;
        END;
        $$;
        CREATE TRIGGER confirmed_promise_append_only
            BEFORE UPDATE OR DELETE ON confirmed_promise
            FOR EACH ROW EXECUTE FUNCTION confirmed_promise_reject_change();
        """
    )
    op.execute(f"REVOKE ALL ON confirmed_promise FROM {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON confirmed_promise TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE confirmed_promise")
    op.execute("DROP FUNCTION confirmed_promise_reject_change()")
