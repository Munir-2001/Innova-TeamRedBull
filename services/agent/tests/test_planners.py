"""Planner filter: hidden while planner_assignment is empty; maps a planner to supplier accounts."""

import pytest
from sqlalchemy import text

from innova_agent import db, planners
from innova_agent.db import session_scope

pytestmark = pytest.mark.db


def _user(email: str, name: str) -> int:
    with db.get_engine().begin() as conn:
        return int(
            conn.execute(
                text(
                    "INSERT INTO users (email, display_name, role, password_hash) "
                    "VALUES (:e, :n, 'planner', 'x') RETURNING id"
                ),
                {"e": email, "n": name},
            ).scalar_one()
        )


def test_no_assignments_means_no_planners(clean_db: str) -> None:
    with session_scope() as session:
        assert planners.list_planners(session) == []
        assert planners.supplier_accounts(session, 1) == []


def test_assignments_map_planners_to_suppliers(clean_db: str) -> None:
    ada, bo = _user("ada@example.com", "Ada"), _user("bo@example.com", "Bo")
    with db.get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO planner_assignment (scope_kind, scope_value, user_id) VALUES "
                "('supplier', '19010001', :a), ('supplier', '19010002', :a), "
                "('item_group', 'VLV', :b)"
            ),
            {"a": ada, "b": bo},
        )
    with session_scope() as session:
        assert planners.list_planners(session) == [
            planners.Planner(id=ada, name="Ada"),
            planners.Planner(id=bo, name="Bo"),
        ]
        assert planners.supplier_accounts(session, ada) == ["19010001", "19010002"]
        assert planners.supplier_accounts(session, bo) == []  # item groups: not mapped yet
