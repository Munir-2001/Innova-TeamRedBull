"""Dates written in supplier text: one recogniser for step 01 (PDF cleaning keeps every line that
mentions a date) and step 02 (a model's new date is confirmed against the text).

Explicit forms: dd/mm/yyyy (also `.` and `-`, 2-digit years), dd/mm, ISO yyyy-mm-dd, and month
names in Italian, English, German and French ("26 novembre 2025", "26. November", "November 26,
2025"). Relative forms: today / tomorrow, weekdays, "N giorni / days", "N settimane / weeks",
week numbers ("settimana 48", "KW 48", "CW 48", "wk 48") and end of month.

"Month name, then a number" is the loosest form: the number must not be a quantity (a decimal or
a unit follows: "may 12 units", "marzo 15 pezzi"), and the names that are also common words
("may", "mai", "march", "mars") count only with an ordinal, a year, a label or preposition before
them ("on May 12", "delivery: May 12") or alone at the start of a line (a date cell).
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
# what follows a quantity, never a day: "may 12 units", "marzo 15 pezzi", "maggio 10 %"
_UNIT = (
    r"(?:(?:units?|pz|pzs|pezz[io]|pcs?|pce|stk|stck|st[üu]ck|st|nr|kg|gr|g|mt|m|mm|cm|lt|l|ea|"
    r"each|x|colli|pallets?|bancali|box|boxes|cartons?|sets?|rolls?|pairs?|paia|days?|giorni|gg|"
    r"weeks?|settiman[ae]|hours?|ore|tage|wochen|jours|semaines)\b|%)"
)
NAME_DAY = re.compile(
    r"\b(?P<name>[^\W\d_]+)\s+(?P<day>\d{1,2})(?P<ord>st|nd|rd|th)?\b"
    r"(?!\.\d|,\d{1,3}\b)(?!\s*" + _UNIT + r")"  # not a decimal, not a quantity with its unit
    r"(?:,?\s*(?P<year>\d{4}))?"
)
# month names that are also common words: "may" (the verb), "mai" (Italian "never"), "march"
_AMBIGUOUS = frozenset({"may", "mai", "march", "mars"})
# what makes one of them a date: a line of its own (a date cell), a label or a preposition
_CUE = re.compile(
    r"(?:^|[:(\-–/|]|\b(?:on|by|until|till|before|after|from|since|for|of|eta|etd|date|dated|"
    r"delivery|deliver|ship|ships|shipped|shipping|dispatch|arrival|arrive|arrives|due|il|entro|"
    r"dal|al|am|bis|ab|le|du|au|avant)\b)\s*$"
)
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
WEEK = re.compile(r"(?:settimana|sett\.?|week|wk|kw|cw)\s*n?\.?\s*(\d{1,2})\b")
_REF = date(2024, 1, 1)  # any date: `mentions_date` only asks whether a date is written


def _add(out: set[date], year: int, month: int, day: int) -> None:
    with contextlib.suppress(ValueError):  # not a calendar date
        out.add(date(year, month, day))


def _years(y: str, ed: date) -> list[int]:
    return [int(y)] if y else [ed.year, ed.year + 1]


def _cue_before(text: str, start: int) -> bool:
    """A label or preposition (or nothing) before `start` on its line."""
    return bool(_CUE.search(text[text.rfind("\n", 0, start) + 1 : start]))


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
    for m in NAME_DAY.finditer(tl):
        name, y = m["name"], m["year"] or ""
        if name not in MONTHS:
            continue
        if name in _AMBIGUOUS and not (m["ord"] or y or _cue_before(tl, m.start())):
            continue
        for year in _years(y, ed):
            _add(out, year, MONTHS[name], int(m["day"]))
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


def mentions_calendar_date(text: str) -> bool:
    """A calendar date or a week number: a delivery date. Not the term phrases ("60 giorni",
    "fine mese", weekdays) every terms-and-conditions page is full of."""
    return bool(explicit_dates(text, _REF) or WEEK.search(text.lower()))
