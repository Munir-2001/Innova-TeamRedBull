"""Working days in the engine (post-parity, setting WORKDAYS): the ship days of step 4 on the
Italian calendar, and the delay / margin columns in working days (steps 7 and 9). Table-driven on
hand-built rows across weekends and Italian holidays (25 Apr, 1 May, 2 Jun); synthetic codes only.

2026: 25 Apr is a Saturday, 1 May a Friday, 2 Jun a Tuesday. 2025: 25 Apr is a Friday."""

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from steps.pipeline.impact_event import impact_event
from steps.s04_new_date.arrival import Reslip, arrival_date, delayed_arrivals
from steps.s07_customer_orders.margin import delay_working_days, slack_working_days
from steps.shared.engine.schema import EngineConfig

D = date
OFF = EngineConfig()
ON = replace(OFF, workdays="on")


def ev(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event_id": 1,
        "as_of": D(2026, 4, 1),
        "item": "ITEM-A",
        "date_kind": "ship",
        "new_date": D(2026, 4, 23),
        "d_original": D(2026, 4, 1),
        "qty_used": 100.0,
        "po_qty": 100.0,
        "split_status": "none",
    }
    row.update(over)
    return row


def test_workdays_is_off_by_default() -> None:
    assert EngineConfig().workdays == "off"


@pytest.mark.parametrize(
    ("announced", "date_kind", "off", "on"),
    [
        # Thu + 3: Fri 24; Sat 25 Apr (holiday) and Sun skipped; Mon 27, Tue 28
        (D(2026, 4, 23), "ship", D(2026, 4, 26), D(2026, 4, 28)),
        # Wed + 3: Thu 30; Fri 1 May (holiday), Sat, Sun skipped; Mon 4, Tue 5
        (D(2026, 4, 29), "ship", D(2026, 5, 2), D(2026, 5, 5)),
        # Thu 24 Apr 2025 + 3: Fri 25 Apr (holiday), weekend skipped; Mon 28 .. Wed 30
        (D(2025, 4, 24), "ship", D(2025, 4, 27), D(2025, 4, 30)),
        # Mon + 3 with no closure in between: the same in both modes
        (D(2026, 3, 2), "ship", D(2026, 3, 5), D(2026, 3, 5)),
        # an arrival date gets no ship days in either mode
        (D(2026, 4, 23), "arrival", D(2026, 4, 23), D(2026, 4, 23)),
    ],
)
def test_ship_days_calendar_vs_working(
    announced: date, date_kind: str, off: date, on: date
) -> None:
    event = ev(new_date=announced, date_kind=date_kind)
    assert arrival_date(announced, event, OFF, None) == off
    assert arrival_date(announced, event, ON, None) == on
    assert delayed_arrivals(event, OFF, None)[0] == [(off, 100.0)]
    assert delayed_arrivals(event, ON, None)[0] == [(on, 100.0)]


def test_risk_reslip_stays_in_calendar_days_on_top_of_working_ship_days() -> None:
    slip = Reslip(supplier_p80=4.0, supplier_n=5, all_p80=None)
    risk = replace(ON, arrival="risk")
    # Thu 23 Apr 2026 + 3 working days = Tue 28 Apr, + 4 calendar days = Sat 2 May
    assert arrival_date(D(2026, 4, 23), ev(), risk, slip) == D(2026, 5, 2)


def test_split_parts_both_use_working_days() -> None:
    split = ev(
        split_status="split",
        qty_now=40.0,
        date_now=D(2026, 4, 23),
        qty_later=60.0,
        date_later=D(2026, 4, 29),
    )
    delayed, base = delayed_arrivals(split, ON, None)
    assert delayed == [(D(2026, 4, 28), 40.0), (D(2026, 5, 5), 60.0)]
    assert base == [(D(2026, 4, 1), 100.0)]


@pytest.mark.parametrize(
    ("plan_end", "need", "delay", "expected"),
    [
        # Fri 24 Apr 2026 -> Fri 1 May: Mon 27 .. Thu 30 (25 Apr, 1 May, weekend off)
        (D(2026, 4, 24), D(2026, 4, 23), 7, 4),
        # BOM demand (no production order): from the need date, Thu 24 Apr 2025 -> Mon 28 Apr
        (None, D(2025, 4, 24), 4, 1),
        # Mon 1 Jun 2026 -> Wed 3 Jun: Tue 2 Jun is a holiday
        (D(2026, 6, 1), D(2026, 5, 31), 2, 1),
        # Fri -> Sun: no working day in between, but a calendar delay stays a delay (>= 1)
        (D(2026, 3, 6), D(2026, 3, 5), 2, 1),
        # a plain working week: Mon 2 Mar -> Mon 9 Mar 2026
        (D(2026, 3, 2), D(2026, 3, 1), 7, 5),
        (D(2026, 4, 24), D(2026, 4, 23), 0, 0),
        (None, None, 0, 0),
    ],
)
def test_delay_working_days(
    plan_end: date | None, need: date | None, delay: int, expected: int
) -> None:
    row = {"d_plan_end": plan_end, "need_date": need, "delay_days": delay}
    assert delay_working_days(row) == expected


@pytest.mark.parametrize(
    ("margin", "due", "expected"),
    [
        # late 7 days on Fri 24 Apr 2026: completion Fri 1 May -> 4 working days late
        (-7, D(2026, 4, 24), -4),
        # 7 days early on Fri 1 May 2026 (holiday): Mon 27 .. Thu 30 -> 4
        (7, D(2026, 5, 1), 4),
        # late 2 days on Mon 27 Apr 2026: completion Wed 29 -> -2
        (-2, D(2026, 4, 27), -2),
        # late 1 day on Fri 1 May (holiday): completion Sat 2 May, still late (-1, not 0)
        (-1, D(2026, 5, 1), -1),
        (0, D(2026, 4, 24), 0),
        (None, D(2026, 4, 24), None),
        (-3, None, None),
    ],
)
def test_slack_working_days_keeps_the_sign(
    margin: int | None, due: date | None, expected: int | None
) -> None:
    assert slack_working_days(margin, due) == expected


def test_sentinel_due_date_does_not_stop_the_run() -> None:
    """A customer line due 9999-12-31 (an ERP placeholder) gives a huge margin, not an error."""
    due = D(9999, 12, 31)
    margin = (due - D(2026, 4, 1)).days
    working = slack_working_days(margin, due)
    assert working is not None and 0 < working < margin


def _link(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event_id": 1,
        "as_of": D(2026, 4, 1),
        "level": 1,
        "need_item": "ITEM-A",
        "demand_source": "as_built",
        "pa": "2026",
        "ps": "H",
        "pn": "1",
        "pr": "1",
        "prod_code": "H2026 /1",
        "prod_item": "PROD-1",
        "qty_needed": 100.0,
        "need_date": D(2026, 4, 23),
        "d_plan_start": D(2026, 4, 20),
        "d_plan_end": D(2026, 4, 24),
        "ca": "2026",
        "cn": "1",
        "cr": "1",
        "customer": "2100101",
        "customer_due": D(2026, 4, 27),
        "customer_link_source": "as_built",
        "confidence": "medium",
        "t_prod_completed": None,
        "t_customer_shipped": None,
    }
    row.update(over)
    return row


@pytest.mark.parametrize("cfg", [OFF, ON])
def test_engine_fills_the_working_day_columns_and_keeps_the_calendar_ones(
    cfg: EngineConfig,
) -> None:
    # ship date Wed 29 Apr 2026: arrival Sat 2 May (calendar) or Tue 5 May (working days)
    links, event = impact_event(ev(new_date=D(2026, 4, 29)), [_link()], [], cfg)
    (link,) = links
    arrival = D(2026, 5, 2) if cfg.workdays == "off" else D(2026, 5, 5)
    assert link["cover_new"] == arrival
    assert link["delay_days"] == (arrival - D(2026, 4, 23)).days
    assert link["new_completion"] == D(2026, 4, 24) + (arrival - D(2026, 4, 23))
    assert link["customer_slack"] == (D(2026, 4, 27) - link["new_completion"]).days
    assert link["delay_working_days"] == delay_working_days(link)
    assert link["slack_working_days"] == slack_working_days(
        int(link["customer_slack"]), D(2026, 4, 27)
    )
    assert link["slack_working_days"] < 0
    assert event["max_delay_working_days"] == link["delay_working_days"]
    assert event["max_delay_days"] == link["delay_days"]
