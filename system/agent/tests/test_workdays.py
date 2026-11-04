from datetime import date, timedelta

import pytest

from innova_agent.workdays import add_working_days, is_working_day, working_days_between


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2025, 10, 24), True),  # Friday
        (date(2025, 10, 25), False),  # Saturday
        (date(2025, 12, 25), False),  # Christmas
        (date(2025, 8, 15), False),  # Ferragosto
        (date(2025, 4, 21), False),  # Easter Monday
        (date(2025, 6, 2), False),  # Festa della Repubblica
    ],
)
def test_is_working_day_uses_italian_calendar(day: date, expected: bool) -> None:
    assert is_working_day(day) is expected


def test_closures_are_not_working_days() -> None:
    assert not is_working_day(date(2025, 10, 24), frozenset({date(2025, 10, 24)}))


@pytest.mark.parametrize(
    ("start", "n", "expected"),
    [
        (date(2025, 10, 24), 1, date(2025, 10, 27)),  # Fri + 1 -> Mon
        (date(2025, 10, 27), -1, date(2025, 10, 24)),  # Mon - 1 -> Fri
        (date(2025, 12, 23), 2, date(2025, 12, 29)),  # skips 25, 26 and the weekend
        (date(2025, 8, 13), 2, date(2025, 8, 18)),  # skips Ferragosto and the weekend
        (date(2025, 10, 22), 0, date(2025, 10, 22)),
    ],
)
def test_add_working_days(start: date, n: int, expected: date) -> None:
    assert add_working_days(start, n) == expected


def test_add_working_days_skips_supplier_closures() -> None:
    closures = [date(2025, 10, 27), date(2025, 10, 28)]
    assert add_working_days(date(2025, 10, 24), 1, closures) == date(2025, 10, 29)


def test_working_days_between_is_signed_and_matches_add() -> None:
    start = date(2025, 12, 19)
    end = add_working_days(start, 7)
    assert working_days_between(start, end) == 7
    assert working_days_between(end, start) == -7
    assert working_days_between(start, start) == 0


def test_fast_count_matches_the_day_by_day_definition() -> None:
    """The cached prefix count must equal counting working days in (start, end] one by one."""
    import random

    from innova_agent.workdays import is_working_day

    rng = random.Random(7)
    base = date(2023, 6, 1)
    for _ in range(2000):
        start = base + timedelta(days=rng.randrange(0, 1500))
        end = start + timedelta(days=rng.randrange(-400, 400))
        lo, hi, sign = (start, end, 1) if end >= start else (end, start, -1)
        naive = sign * sum(
            is_working_day(lo + timedelta(days=i)) for i in range(1, (hi - lo).days + 1)
        )
        assert working_days_between(start, end) == naive
