"""Invariants of the reference engine outputs: a clean set passes, each broken rule is named.

Hand-built synthetic tables (two events): event 1 hits one production order (with a T2 of 2 days
in its customer margin) and one BOM demand, event 2 has no demand. Assertions use ids and counts
only.
"""

from collections.abc import Callable
from datetime import date
from typing import Any

import pyarrow as pa
import pytest

from innova_agent.reference.invariants import (
    CHECKS,
    InvariantError,
    assert_invariants,
    check_invariants,
)
from innova_agent.reference.schema import (
    EVENT_COLUMNS,
    IMPACT_EVENT_COLUMNS,
    IMPACT_LINK_COLUMNS,
    LINK_COLUMNS,
    arrow_schema,
)

AS_OF = date(2026, 3, 1)
Tables = dict[str, pa.Table]
Row = dict[str, Any]


def _table(columns: tuple[tuple[str, pa.DataType], ...], rows: list[Row]) -> pa.Table:
    schema = arrow_schema(columns)
    full = [{name: row.get(name) for name in schema.names} for row in rows]
    return pa.Table.from_pylist(full, schema=schema)


def _events() -> pa.Table:
    base = {"as_of": AS_OF, "item": "ITEM-ZZ", "d_original": date(2026, 3, 5)}
    return _table(
        EVENT_COLUMNS,
        [
            {**base, "event_id": 1, "new_date": date(2026, 3, 12)},
            {**base, "event_id": 2, "new_date": date(2026, 3, 20)},
        ],
    )


def _links() -> pa.Table:
    base = {"event_id": 1, "as_of": AS_OF, "level": 1, "p_order": date(2026, 2, 1)}
    return _table(
        LINK_COLUMNS,
        [
            {**base, "demand_source": "as_built", "customer_link_source": "mrp"},
            {**base, "demand_source": "bom", "customer_link_source": "bom"},
            {
                **base,
                "demand_source": "as_built",
                "customer_link_source": "already_shipped",
                "t_customer_shipped": date(2026, 2, 20),
            },
        ],
    )


def _impact_links() -> pa.Table:
    base = {
        "event_id": 1,
        "as_of": AS_OF,
        "level": 1,
        "qty_needed": 10.0,
        "t2_days": 0,
        "t2_source": "none",
    }
    return _table(
        IMPACT_LINK_COLUMNS,
        [
            {
                **base,
                "demand_source": "as_built",
                "need_date": date(2026, 3, 10),
                "cover_base": date(2026, 3, 5),
                "cover_new": date(2026, 3, 12),
                "delay_days": 5,
                "d_plan_end": date(2026, 3, 11),
                "new_completion": date(2026, 3, 16),
                "customer_due": date(2026, 3, 14),
                "customer_link_source": "mrp",
                "customer_slack": -4.0,  # due - new completion (-2) - T2 (2)
                "t2_days": 2,
                "t2_source": "median",
                "hit": True,
                "ca": "1234567",
            },
            {
                **base,
                "demand_source": "bom",
                "need_date": date(2026, 3, 20),
                "cover_base": date(2026, 3, 5),
                "cover_new": date(2026, 3, 5),
                "delay_days": 0,
                "customer_due": date(2026, 4, 1),
                "customer_link_source": "bom",
                "customer_slack": 0.0,
                "hit": False,
            },
        ],
    )


def _impact_events() -> pa.Table:
    return _table(
        IMPACT_EVENT_COLUMNS,
        [
            {
                "event_id": 1,
                "as_of": AS_OF,
                "demands": 2,
                "demands_hit": 1,
                "prod_orders_hit": 1,
                "customer_lines_hit": 1,
                "customers_hit": 1,
                "short_qty": 10.0,
                "worst_slack": -4.0,
                "max_delay_days": 5,
                "proposal": "chase_and_reconfirm_customers",
                "priority": round(2 * 6 / 9, 3),  # (1 + 1 line) * (1 + 5 days) / 9 days to the need
            },
            {
                "event_id": 2,
                "as_of": AS_OF,
                "demands": 0,
                "demands_hit": 0,
                "prod_orders_hit": 0,
                "customer_lines_hit": 0,
                "customers_hit": 0,
                "short_qty": 0.0,
                "max_delay_days": 0,
                "proposal": "accept",
                "priority": 0.0,
            },
        ],
    )


def _clean() -> Tables:
    return {
        "events": _events(),
        "links": _links(),
        "impact_links": _impact_links(),
        "impact_events": _impact_events(),
    }


def _set(tables: Tables, table: str, index: int, column: str, value: object) -> Tables:
    """A copy of the tables with one cell changed (the originals stay as they are)."""
    rows = tables[table].to_pylist()
    rows[index] = {**rows[index], column: value}
    return {**tables, table: pa.Table.from_pylist(rows, schema=tables[table].schema)}


def _run(tables: Tables) -> list[str]:
    return check_invariants(
        tables["events"], tables["links"], tables["impact_links"], tables["impact_events"]
    )


Breaker = Callable[[Tables], Tables]
BREAKERS: dict[str, Breaker] = {
    "short_qty_negative": lambda t: _set(t, "impact_events", 0, "short_qty", -1.0),
    "delay_days_negative": lambda t: _set(t, "impact_links", 0, "delay_days", -1),
    "max_delay_days_negative": lambda t: _set(t, "impact_events", 0, "max_delay_days", -1),
    "cover_without_extra_delay": lambda t: _set(
        t, "impact_links", 0, "cover_new", date(2026, 3, 5)
    ),
    "customer_slack_as_built": lambda t: _set(t, "impact_links", 0, "customer_slack", 0.0),
    "customer_slack_bom": lambda t: _set(t, "impact_links", 1, "customer_slack", 3.0),
    "t2_days": lambda t: _set(t, "impact_links", 1, "t2_source", "mean"),
    "new_completion": lambda t: _set(t, "impact_links", 0, "new_completion", date(2026, 3, 17)),
    "hit_flag": lambda t: _set(t, "impact_links", 1, "hit", True),
    "links_p_order_after_as_of": lambda t: _set(t, "links", 0, "p_order", date(2026, 3, 2)),
    "links_prod_completed_by_as_of": lambda t: _set(
        t, "links", 0, "t_prod_completed", date(2026, 2, 28)
    ),
    "links_customer_shipped_by_as_of": lambda t: _set(
        t, "links", 0, "t_customer_shipped", date(2026, 2, 28)
    ),
    "impact_prod_completed_by_as_of": lambda t: _set(
        t, "impact_links", 0, "t_prod_completed", AS_OF
    ),
    "impact_customer_shipped_by_as_of": lambda t: _set(
        t, "impact_links", 0, "t_customer_shipped", AS_OF
    ),
    "proposal_unknown": lambda t: _set(t, "impact_events", 0, "proposal", "wait"),
    "no_hit_proposal": lambda t: _set(t, "impact_events", 1, "proposal", "chase"),
    "no_hit_priority": lambda t: _set(t, "impact_events", 1, "priority", 0.5),
    "hit_priority_positive": lambda t: _set(t, "impact_events", 0, "priority", 0.0),
    "event_demands": lambda t: _set(t, "impact_events", 0, "demands", 3),
    "event_demands_hit": lambda t: _set(t, "impact_events", 0, "demands_hit", 2),
    "event_max_delay_days": lambda t: _set(t, "impact_events", 0, "max_delay_days", 9),
    "priority_recompute": lambda t: _set(t, "impact_events", 0, "priority", 2.0),
    "impact_event_without_event": lambda t: _set(t, "impact_events", 1, "event_id", 3),
    "event_without_impact_event": lambda t: _set(t, "events", 1, "event_id", 3),
    "impact_event_duplicate": lambda t: _set(t, "impact_events", 1, "event_id", 1),
    "impact_link_without_event": lambda t: _set(t, "impact_links", 1, "event_id", 9),
}


def test_clean_set_passes() -> None:
    assert _run(_clean()) == []


def test_every_check_has_a_breaker() -> None:
    assert {c.name for c in CHECKS} == set(BREAKERS)


@pytest.mark.parametrize("name", sorted(BREAKERS))
def test_breaking_one_rule_names_it(name: str) -> None:
    problems = _run(BREAKERS[name](_clean()))

    assert f"{name}: 1 rows" in problems


def test_assert_invariants_raises_with_problems() -> None:
    tables = _set(_clean(), "impact_events", 0, "short_qty", -5.0)

    with pytest.raises(InvariantError) as info:
        assert_invariants(
            tables["events"], tables["links"], tables["impact_links"], tables["impact_events"]
        )

    assert info.value.problems == ("short_qty_negative: 1 rows",)
    assert "short_qty_negative" in str(info.value)


def test_assert_invariants_passes_clean_set() -> None:
    tables = _clean()
    assert_invariants(
        tables["events"], tables["links"], tables["impact_links"], tables["impact_events"]
    )
