"""role model v2: buyer / mrp_controller / sales roles, and planner assignments by buyer code

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-03

Upgrade:
- `user_role` gains `buyer`, `mrp_controller` and `sales`; every user keeps its row: planner ->
  buyer, controller -> mrp_controller (admin unchanged). The database then holds the v2 names;
  with ROLE_MODEL=legacy (default) the app reads them back as planner / controller
  (`innova_agent.roles.effective_role`), so nothing changes for the user.
- `planner_assignment` may give one supplier (or buyer code) to several users (a buyer and a
  backup): unique (user_id, scope_kind, scope_value) instead of (scope_kind, scope_value); new
  scope kind `buyer_code` (`item_master.ar_codappr`).

Downgrade (no user is lost): buyer -> planner, mrp_controller -> controller, sales -> controller
(read-only, as sales); `user_role` back to its three values; `buyer_code` assignments and the
extra users of a shared supplier are removed (the lowest id is kept), the old constraints back.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_VALUES = ("buyer", "mrp_controller", "sales")
TO_V2 = (("planner", "buyer"), ("controller", "mrp_controller"))
TO_LEGACY = (("buyer", "planner"), ("mrp_controller", "controller"), ("sales", "controller"))
REMAP = sa.text("UPDATE users SET role = :new WHERE role::text = :old")


def _remap(pairs: tuple[tuple[str, str], ...]) -> None:
    bind = op.get_bind()
    for old, new in pairs:
        bind.execute(REMAP, {"old": old, "new": new})


def upgrade() -> None:
    # a new enum value can only be used once committed: add them outside the migration's
    # transaction, then map the rows
    with op.get_context().autocommit_block():
        for value in NEW_VALUES:
            op.execute(f"ALTER TYPE user_role ADD VALUE IF NOT EXISTS '{value}'")
    _remap(TO_V2)

    op.drop_constraint("planner_assignment_scope", "planner_assignment", type_="unique")
    op.create_unique_constraint(
        "planner_assignment_scope", "planner_assignment", ["user_id", "scope_kind", "scope_value"]
    )
    op.drop_constraint("planner_assignment_kind", "planner_assignment", type_="check")
    op.create_check_constraint(
        "planner_assignment_kind",
        "planner_assignment",
        "scope_kind IN ('supplier', 'item_group', 'buyer_code')",
    )
    op.create_index("planner_assignment_user", "planner_assignment", ["user_id"])


def downgrade() -> None:
    op.drop_index("planner_assignment_user", table_name="planner_assignment")
    op.execute("DELETE FROM planner_assignment WHERE scope_kind = 'buyer_code'")
    op.execute(
        "DELETE FROM planner_assignment p USING planner_assignment q "
        "WHERE p.scope_kind = q.scope_kind AND p.scope_value = q.scope_value AND p.id > q.id"
    )
    op.drop_constraint("planner_assignment_kind", "planner_assignment", type_="check")
    op.create_check_constraint(
        "planner_assignment_kind", "planner_assignment", "scope_kind IN ('supplier', 'item_group')"
    )
    op.drop_constraint("planner_assignment_scope", "planner_assignment", type_="unique")
    op.create_unique_constraint(
        "planner_assignment_scope", "planner_assignment", ["scope_kind", "scope_value"]
    )

    # Postgres cannot drop an enum value: map the rows, then rebuild the type with three values
    op.execute("ALTER TABLE users ALTER COLUMN role TYPE text")
    _remap(TO_LEGACY)
    op.execute("DROP TYPE user_role")
    op.execute("CREATE TYPE user_role AS ENUM ('planner', 'controller', 'admin')")
    op.execute("ALTER TABLE users ALTER COLUMN role TYPE user_role USING role::user_role")
