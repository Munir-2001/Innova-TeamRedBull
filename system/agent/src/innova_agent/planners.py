"""Planner assignments (supplier account, buyer code or item group → user).

The ERP export has no planner field, so the table starts empty and the UI hides the planner
filter until someone fills it (open question for Innova, see docs/reference/decisions.md). The admin
fills it on Settings → Supplier assignments. Supplier and buyer-code scopes drive planner scoping
(`innova_agent.scoping`, PLANNER_SCOPING=on); item-group scopes are stored but not applied until
the grouping is confirmed. A supplier may be assigned to several users (migration 0006).
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

SUPPLIER, BUYER_CODE = "supplier", "buyer_code"


@dataclass(frozen=True)
class Planner:
    id: int
    name: str


def list_planners(session: Session) -> list[Planner]:
    rows = session.execute(
        text(
            "SELECT DISTINCT u.id, u.display_name FROM planner_assignment p "
            "JOIN users u ON u.id = p.user_id WHERE u.is_active ORDER BY u.display_name, u.id"
        )
    ).all()
    return [Planner(id=int(r.id), name=str(r.display_name)) for r in rows]


def supplier_accounts(session: Session, user_id: int) -> list[str]:
    rows = session.execute(
        text(
            "SELECT scope_value FROM planner_assignment "
            "WHERE user_id = :u AND scope_kind = 'supplier' ORDER BY scope_value"
        ),
        {"u": user_id},
    ).all()
    return [str(r.scope_value) for r in rows]


def assignment(session: Session, user_id: int) -> tuple[frozenset[str], frozenset[str]]:
    """The user's (supplier accounts, buyer codes)."""
    rows = session.execute(
        text(
            "SELECT scope_kind, scope_value FROM planner_assignment "
            "WHERE user_id = :u AND scope_kind IN ('supplier', 'buyer_code')"
        ),
        {"u": user_id},
    ).all()
    suppliers = frozenset(str(r.scope_value) for r in rows if r.scope_kind == SUPPLIER)
    codes = frozenset(str(r.scope_value) for r in rows if r.scope_kind == BUYER_CODE)
    return suppliers, codes


def set_assignment(
    session: Session, user_id: int, *, suppliers: frozenset[str], buyer_codes: frozenset[str]
) -> None:
    """Replace the user's supplier and buyer-code assignments (flushed; the caller commits)."""
    session.execute(
        text(
            "DELETE FROM planner_assignment "
            "WHERE user_id = :u AND scope_kind IN ('supplier', 'buyer_code')"
        ),
        {"u": user_id},
    )
    rows = [{"u": user_id, "k": SUPPLIER, "v": v} for v in sorted(suppliers)] + [
        {"u": user_id, "k": BUYER_CODE, "v": v} for v in sorted(buyer_codes)
    ]
    if rows:
        session.execute(
            text(
                "INSERT INTO planner_assignment (user_id, scope_kind, scope_value) "
                "VALUES (:u, :k, :v)"
            ),
            rows,
        )
    session.flush()
