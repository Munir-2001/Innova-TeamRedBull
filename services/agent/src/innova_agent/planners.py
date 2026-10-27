"""Planner assignments (supplier account or item group → planner user).

The ERP export has no planner field, so the table starts empty and the UI hides the planner
filter until someone fills it (open question for Innova, see docs/decisions.md). Only supplier
scopes filter lines today; item-group scopes are stored but not applied until the grouping is
confirmed.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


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
