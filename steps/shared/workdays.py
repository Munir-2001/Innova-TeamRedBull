"""Working-day arithmetic on the Italian calendar, plus optional extra closure days."""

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


@lru_cache(maxsize=64)
def _year_prefix(year: int) -> tuple[int, ...]:
    """prefix[i] = working days from 1 Jan to day i of the year (1-based), both included."""
    counts = [0]
    day = date(year, 1, 1)
    while day.year == year:
        counts.append(counts[-1] + is_working_day(day))
        day += timedelta(days=1)
    return tuple(counts)


@lru_cache(maxsize=64)
def _before_year(year: int) -> int:
    """Working days in all years from 2000 up to (not including) `year`; may be negative."""
    if year == 2000:
        return 0
    if year > 2000:
        return _before_year(year - 1) + _year_prefix(year - 1)[-1]
    return _before_year(year + 1) - _year_prefix(year)[-1]


def _index(day: date) -> int:
    return _before_year(day.year) + _year_prefix(day.year)[day.timetuple().tm_yday]


def working_days_between(start: date, end: date, closures: Iterable[date] = ()) -> int:
    """Working days in (start, end]; negative if end < start."""
    if end == start:
        return 0
    closed = frozenset(closures)
    if not closed:  # fast path: cached prefix counts per year
        return _index(end) - _index(start)
    lo, hi, sign = (start, end, 1) if end > start else (end, start, -1)
    count = sum(
        1
        for offset in range(1, (hi - lo).days + 1)
        if is_working_day(lo + timedelta(days=offset), closed)
    )
    return sign * count
