from datetime import date, timedelta

import pytest

from steps.shared.workdays import add_working_days, is_working_day, working_days_between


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

    from steps.shared.workdays import is_working_day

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


def _naive(start: date, end: date, closures: frozenset[date] = frozenset()) -> int:
    lo, hi, sign = (start, end, 1) if end >= start else (end, start, -1)
    return sign * sum(
        is_working_day(lo + timedelta(days=i), closures) for i in range((hi - lo).days + 1) if i
    )


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2100, 11, 1), date(2101, 2, 1)),  # the holiday calendar ends in 2100
        (date(9999, 10, 1), date(9999, 12, 31)),  # sentinel dates of ERP exports
    ],
)
def test_calendar_edges_match_the_day_by_day_definition(start: date, end: date) -> None:
    assert working_days_between(start, end) == _naive(start, end)
    assert working_days_between(end, start) == -_naive(start, end)


def test_sentinel_date_counts_without_error() -> None:
    """A sentinel due date (9999-12-31) must not stop an engine run (RecursionError before)."""
    mid, far = date(2026, 1, 1), date(9999, 12, 31)
    total = working_days_between(mid, far)
    assert total == -working_days_between(far, mid)
    # additive: split at a date between the two
    cut = mid + (far - mid) // 2
    assert total == working_days_between(mid, cut) + working_days_between(cut, far)


def test_closures_count_once_and_only_on_working_days() -> None:
    # a Monday, a Saturday and Christmas: only the Monday removes a working day
    closures = frozenset({date(2025, 10, 27), date(2025, 10, 25), date(2025, 12, 25)})
    start, end = date(2025, 10, 1), date(2026, 1, 31)
    assert working_days_between(start, end, closures) == _naive(start, end, closures)
    assert working_days_between(start, end, closures) == working_days_between(start, end) - 1
    assert working_days_between(end, start, closures) == -_naive(start, end, closures)
