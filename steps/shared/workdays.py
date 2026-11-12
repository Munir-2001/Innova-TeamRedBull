"""Working-day arithmetic on the Italian calendar, plus optional extra closure days."""

from bisect import bisect_right
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import holidays

SATURDAY = 5
ROME = ZoneInfo("Europe/Rome")


def today_in_rome(now: datetime | None = None) -> date:
    """Business date in Italy. The web app uses the same clock, so an agent container running
    in UTC does not reject the web's `as_of` as "in the future" just after midnight in Rome."""
    return (now or datetime.now(ROME)).astimezone(ROME).date()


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


@lru_cache(maxsize=1)
def _weekday_holidays() -> tuple[date, ...]:
    """Every Italian holiday that falls Monday-Friday, sorted. The `holidays` package knows the
    years start_year..end_year only (none outside), so this is the whole calendar, and a date in
    any year (sentinels such as 9999-12-31 included) is counted without a per-year loop."""
    known = holidays.country_holidays("IT")
    years = range(known.start_year, known.end_year + 1)
    days = holidays.country_holidays("IT", years=years)
    return tuple(sorted(d for d in days if d.weekday() < SATURDAY))


def _index(day: date) -> int:
    """Working days from 1 Jan of year 1 up to `day`, both included (no closures)."""
    ordinal = day.toordinal()  # 1 = Monday 1 Jan of year 1
    weekdays = 5 * (ordinal // 7) + min(ordinal % 7, 5)
    return weekdays - bisect_right(_weekday_holidays(), day)


def working_days_between(start: date, end: date, closures: Iterable[date] = ()) -> int:
    """Working days in (start, end]; negative if end < start. Any dates in 1..9999."""
    lo, hi, sign = (start, end, 1) if end >= start else (end, start, -1)
    closed = sum(1 for c in frozenset(closures) if lo < c <= hi and is_working_day(c))
    return sign * (_index(hi) - _index(lo) - closed)
