"""Value of the delay (post-parity, `steps.s09_proposal.value`): the distinct customer lines that
ship late and the delayed part of the PO line, in exported line values. Table-driven on
hand-built rows; synthetic codes only."""

from datetime import date
from typing import Any

import pytest

from steps.pipeline.impact_event import impact_event
from steps.s09_proposal.value import value_customers_late, value_po_delayed
from steps.shared.engine.schema import EngineConfig

D = date


def lk(
    cn: str = "1", slack: float | None = -3.0, value: float | None = 1000.0, **over: Any
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "ca": "2026",
        "cn": cn,
        "cr": "1",
        "hit": True,
        "customer_slack": slack,
        "customer_line_value": value,
    }
    row.update(over)
    return row


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        ((), 0.0),
        # two links (e.g. two production orders or levels) to the same customer line: once
        ((lk("1", -3.0, 1000.0), lk("1", -5.0, 1000.0, level=2)), 1000.0),
        ((lk("1", -3.0, 1000.0), lk("2", -1.0, 250.5)), 1250.5),
        # only late lines count: on time, no slack, or not hit
        ((lk("1", 2.0), lk("2", None), lk("3", -4.0, hit=False), lk("4", 0.0)), 0.0),
        ((lk("1", -3.0, 1000.0), lk("2", 4.0, None)), 1000.0),  # no value, but not late
        # a late line without a value: unknown, never 0
        ((lk("1", -3.0, None),), None),
        ((lk("1", -3.0, 1000.0), lk("2", -1.0, None)), None),
        # credit / return lines (value <= 0) are not value at risk: left out, never subtracted
        ((lk("1", -3.0, 1000.0), lk("2", -1.0, -200.0)), 1000.0),
        ((lk("1", -3.0, 1000.0), lk("2", -1.0, 0.0)), 1000.0),
        ((lk("1", -3.0, -200.0),), 0.0),
        # the same credit line through two links: still left out
        ((lk("1", -3.0, -200.0), lk("1", -5.0, -200.0, level=2), lk("2", -1.0, 300.0)), 300.0),
    ],
)
def test_value_customers_late(links: tuple[dict[str, Any], ...], expected: float | None) -> None:
    assert value_customers_late(list(links)) == expected


@pytest.mark.parametrize(
    ("po_value", "ordered", "delayed", "expected"),
    [
        (5000.0, 100.0, 100.0, 5000.0),
        (5000.0, 100.0, 40.0, 2000.0),  # a partial: only the delayed quantity
        (1000.0, 3.0, 1.0, 333.33),  # cents
        (None, 100.0, 40.0, None),  # no line value: null, no crash
        (5000.0, None, 40.0, None),
        (5000.0, 0.0, 40.0, None),  # no ordered quantity to divide by
    ],
)
def test_value_po_delayed(
    po_value: float | None, ordered: float | None, delayed: float, expected: float | None
) -> None:
    event = {"po_line_value": po_value, "po_line_qty": ordered}
    assert value_po_delayed(event, delayed) == expected


def _event(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event_id": 1,
        "as_of": D(2026, 3, 2),
        "item": "ITEM-A",
        "date_kind": "arrival",
        "new_date": D(2026, 3, 20),
        "d_original": D(2026, 3, 5),
        "qty_used": 40.0,
        "po_qty": 100.0,
        "split_status": "none",
        "po_line_value": 5000.0,
        "po_line_qty": 100.0,
    }
    row.update(over)
    return row


def _link(pn: str, level: int = 1, value: float | None = 1200.0, **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event_id": 1,
        "as_of": D(2026, 3, 2),
        "level": level,
        "need_item": "ITEM-A" if level == 1 else "SUB-1",
        "demand_source": "as_built",
        "pa": "2026",
        "ps": "H",
        "pn": pn,
        "pr": "1",
        "prod_code": f"H2026 /{pn}",
        "prod_item": "SUB-1" if level == 1 else "PROD-1",
        "qty_needed": 20.0,
        "need_date": D(2026, 3, 10) if level == 1 else D(2026, 3, 13),
        "d_plan_start": D(2026, 3, 9),
        "d_plan_end": D(2026, 3, 11) if level == 1 else D(2026, 3, 14),
        "ca": "2026",
        "cn": "500",
        "cr": "1",
        "customer": "2100101",
        "customer_due": D(2026, 3, 16),
        "customer_link_source": "as_built",
        "confidence": "medium",
        "t_prod_completed": None,
        "t_customer_shipped": None,
        "customer_line_value": value,
    }
    row.update(over)
    return row


@pytest.mark.parametrize(
    ("value", "expected_customers", "expected_po"),
    [
        (1200.0, 1200.0, 2000.0),  # two links to one customer line: counted once
        (None, None, 2000.0),  # the customer line has no value: null, no crash
    ],
)
def test_engine_event_values(
    value: float | None, expected_customers: float | None, expected_po: float
) -> None:
    links = [_link("1", value=value), _link("2", level=2, value=value)]
    out_links, event = impact_event(_event(), links, [], EngineConfig())
    late = [r for r in out_links if r["hit"] and (r["customer_slack"] or 0) < 0]
    assert len(late) == 2  # both links hit the same customer line
    assert event["customer_lines_hit"] == 1
    assert [r["customer_line_value"] for r in out_links] == [value, value]
    assert event["value_customers_late"] == expected_customers
    assert event["value_po_delayed"] == expected_po  # 5000 x 40 / 100


def test_no_demand_event_still_values_the_po_line() -> None:
    _, event = impact_event(_event(), [], [], EngineConfig())
    assert event["value_customers_late"] == 0.0
    assert event["value_po_delayed"] == 2000.0
    _, unknown = impact_event(_event(po_line_value=None), [], [], EngineConfig())
    assert unknown["value_po_delayed"] is None
