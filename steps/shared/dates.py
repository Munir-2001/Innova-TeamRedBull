"""Dates written in supplier text: one recogniser for step 01 (PDF cleaning keeps every line that
mentions a date) and step 02 (a model's new date is confirmed against the text).

Explicit forms: dd/mm/yyyy (also `.` and `-`, 2-digit years), dd/mm, ISO yyyy-mm-dd, and month
names in Italian, English, German and French ("26 novembre 2025", "26. November"); the month
first ("November 26, 2025") only in English and never before a unit word ("may 12 units", "marzo
15 pezzi" are quantities, not dates). Relative forms: today / tomorrow, weekdays, "N giorni /
days", "N settimane / weeks", week numbers ("settimana 48", "KW 48", "CW 48", "wk 48") and end of
month.
"""

import contextlib
import re
from datetime import date, timedelta

_MONTH_NAMES = (
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
    "january february march april may june july august september october november december",
    "januar februar märz april mai juni juli august september oktober november dezember",
    "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
)
MONTHS = {m: i + 1 for names in _MONTH_NAMES for i, m in enumerate(names.split())}
# "month day" is an English form; in Italian, German and French a name before a number is a
# quantity or a duration far more often than a date ("mai 15 giorni", "marzo 15 pezzi")
EN_MONTHS = {m: i + 1 for i, m in enumerate(_MONTH_NAMES[1].split())}
_UNITS = (
    r"units?|pcs?|pieces?|pz|pezz[io]|nr|qty|kg|kgs|mt|mm|cm|m|lt|l|boxe?s?|pallets?|colli|"
    r"cartons?|days?|giorni|gg|weeks?|settiman[ae]|months?|mesi|hours?|ore|%"
)
DAYS = {
    "luned": 0,
    "marted": 1,
    "mercoled": 2,
    "gioved": 3,
    "venerd": 4,
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
}
NUMERIC = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\b")
DAY_MONTH = re.compile(r"\b(\d{1,2})[/.](\d{1,2})\b(?![/.]\d)")
DAY_NAME = re.compile(r"\b(\d{1,2})\.?\s+([^\W\d_]+)\.?,?\s*(\d{4})?")
NAME_DAY = re.compile(
    r"\b([^\W\d_]+)\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*(?:" + _UNITS + r")(?![^\W\d_]))"
    r",?\s*(\d{4})?"
)
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
WEEK = re.compile(r"(?:settimana|sett\.?|week|wk|kw|cw)\s*n?\.?\s*(\d{1,2})\b")
_REF = date(2024, 1, 1)  # any date: `mentions_date` only asks whether a date is written


def _add(out: set[date], year: int, month: int, day: int) -> None:
    with contextlib.suppress(ValueError):  # not a calendar date
        out.add(date(year, month, day))


def _years(y: str, ed: date) -> list[int]:
    return [int(y)] if y else [ed.year, ed.year + 1]


def explicit_dates(text: str, ed: date) -> set[date]:
    """Every calendar date written in `text`; a date without a year is this year or next."""
    out: set[date] = set()
    for d, m, y in NUMERIC.findall(text):
        _add(out, int(y) + 2000 if int(y) < 100 else int(y), int(m), int(d))
    for d, m in DAY_MONTH.findall(text):
        for year in (ed.year, ed.year + 1):
            _add(out, year, int(m), int(d))
    tl = text.lower()
    for d, name, y in DAY_NAME.findall(tl):
        if name in MONTHS:
            for year in _years(y, ed):
                _add(out, year, MONTHS[name], int(d))
    for name, d, y in NAME_DAY.findall(tl):
        if name in EN_MONTHS:
            for year in _years(y, ed):
                _add(out, year, EN_MONTHS[name], int(d))
    for y, m, d in ISO.findall(text):
        _add(out, int(y), int(m), int(d))
    return out


def _working_days_after(ed: date, n: int) -> date:
    day, counted = ed, 0
    while counted < n:
        day += timedelta(1)
        if day.weekday() < 5:
            counted += 1
    return day


def relative_dates(text: str, ed: date) -> set[date]:
    """The dates relative expressions in `text` point to, counted from the email date `ed`."""
    tl, out = text.lower(), set()
    if re.search(r"\boggi\b|\btoday\b", tl):
        out.add(ed)
    if re.search(r"\bdomani\b|\btomorrow\b", tl):
        out.add(ed + timedelta(1))
    if "dopodomani" in tl:
        out.add(ed + timedelta(2))
    for key, weekday in DAYS.items():
        if re.search(r"\b" + key, tl):
            delta = (weekday - ed.weekday()) % 7 or 7
            out |= {ed + timedelta(delta), ed + timedelta(delta + 7)}
    for n in re.findall(r"(\d{1,3})\s*(?:gg|giorni|days)", tl):
        out |= {ed + timedelta(int(n)), _working_days_after(ed, int(n))}
    for n in re.findall(r"(\d{1,2})\s*(?:settiman[ae]|weeks?)\b", tl):
        out.add(ed + timedelta(7 * int(n)))
    for wk in WEEK.findall(tl):
        for year in (ed.year, ed.year + 1):
            with contextlib.suppress(ValueError):  # week 53 of a 52-week year, week 0
                out |= {
                    date.fromisocalendar(year, int(wk), 1),
                    date.fromisocalendar(year, int(wk), 5),
                }
    if re.search(r"fine mese|end of (the )?month", tl):
        next_month = date(ed.year + (ed.month == 12), ed.month % 12 + 1, 1)
        out.add(next_month - timedelta(1))
    return out


def mentions_date(text: str) -> bool:
    """Whether `text` writes a date in any form the two functions above understand."""
    return bool(explicit_dates(text, _REF) or relative_dates(text, _REF))
