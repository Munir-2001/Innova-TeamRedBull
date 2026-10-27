"""Working-day arithmetic on the Italian calendar, plus optional extra closure days."""

from collections.abc import Iterable
from datetime import date, timedelta
from functools import lru_cache

import holidays

SATURDAY = 5


@lru_cache(maxsize=32)
def _italian_holidays(year: int) -> frozenset[date]:
    return frozenset(holidays.country_holidays("IT", years=year).keys())


def is_working_day(day: date, closures: frozenset[date] = frozenset()) -> bool:
    return (
        day.weekday() < SATURDAY and day not in _italian_holidays(day.year) and day not in closures
    )


def add_working_days(start: date, n: int, closures: Iterable[date] = ()) -> date:
    """Move `n` working days from `start` (n may be negative). n == 0 returns `start`."""
    closed = frozenset(closures)
    step = 1 if n >= 0 else -1
    remaining = abs(n)
    day = start
    while remaining:
        day += timedelta(days=step)
        if is_working_day(day, closed):
            remaining -= 1
    return day


def working_days_between(start: date, end: date, closures: Iterable[date] = ()) -> int:
    """Working days in (start, end]; negative if end < start."""
    if end == start:
        return 0
    closed = frozenset(closures)
    lo, hi, sign = (start, end, 1) if end > start else (end, start, -1)
    count = sum(
        1
        for offset in range(1, (hi - lo).days + 1)
        if is_working_day(lo + timedelta(days=offset), closed)
    )
    return sign * count
