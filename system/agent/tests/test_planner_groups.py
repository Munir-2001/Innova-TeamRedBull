"""Planner groups (`steps/s03_po_line/groups.py`, plan S10): Late / Confirmed / Open question
from the event type and the engine's dates, table-driven."""

from datetime import date

import pytest

from steps.s03_po_line.groups import PLANNER_GROUPS, PlannerGroup, planner_group
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_TYPE

ORIGINAL = date(2025, 6, 10)


@pytest.mark.parametrize(
    ("event_type", "new_date", "d_original", "expected"),
    [
        pytest.param("delay_notice", date(2025, 6, 11), ORIGINAL, "late", id="later_is_late"),
        pytest.param(
            "order_confirmation", ORIGINAL, ORIGINAL, "confirmed", id="same_day_confirmed"
        ),
        pytest.param(
            "anticipation", date(2025, 6, 3), ORIGINAL, "confirmed", id="earlier_confirmed"
        ),
        pytest.param(
            "solicitation",
            date(2025, 6, 30),
            ORIGINAL,
            "open_question",
            id="solicitation_open_even_with_date",
        ),
        pytest.param("order_confirmation", date(2025, 6, 3), None, "late", id="no_original_date"),
        pytest.param("delay_notice", None, ORIGINAL, "open_question", id="no_new_date"),
        # a confirmation can be late: the dates decide, not the type
        pytest.param(
            "order_confirmation", date(2025, 7, 1), ORIGINAL, "late", id="late_confirmation"
        ),
        pytest.param(" Solicitation ", None, None, "open_question", id="solicitation_untrimmed"),
        pytest.param(None, date(2025, 6, 11), ORIGINAL, "late", id="no_event_type"),
        pytest.param(
            PREDICTED_EVENT_TYPE, date(2025, 6, 11), ORIGINAL, "late", id="predicted_is_late"
        ),
    ],
)
def test_planner_group(
    event_type: str | None,
    new_date: date | None,
    d_original: date | None,
    expected: PlannerGroup,
) -> None:
    assert planner_group(event_type, new_date, d_original) == expected


def test_the_groups_in_display_order() -> None:
    assert PLANNER_GROUPS == ("late", "confirmed", "open_question")
