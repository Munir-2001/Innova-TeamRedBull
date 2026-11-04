"""What-if parsing: a date and an optional share or quantity, from the question or from explicit
fields, and the arrival parts handed to the `impact` tool.

Dates (relative ones against `as_of`): ISO `2025-07-10`, `10/07/2025` (day first), `10 Jul`,
`10 luglio`, `July 10`, a weekday (`Friday`, `venerdì` = the next such weekday after as_of),
`today`/`oggi`, `tomorrow`/`domani`. A date without a year is the next one on or after as_of.
Share or quantity: `half`/`metà` (0.5), `30%`, `20 pcs`/`20 pezzi`.

One part = the whole quantity on the date. With a share or quantity smaller than the whole: two
parts, that share on the date and the rest at the current expected arrival. Nothing is computed
here beyond splitting the quantity: the impact comes from the tools.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from innova_agent.assistant.text import MONTHS, WEEKDAYS, normalise
from innova_agent.tools.models import ArrivalPart, ExpectedArrivalOutput

HALF = 0.5
QTY_DECIMALS = 3

_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DMY = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")
_DAY_MONTH = re.compile(r"\b(\d{1,2})\s+([a-z]+)\.?(?:\s+(\d{4}))?\b")
_MONTH_DAY = re.compile(r"\b([a-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(\d{4}))?")
_WEEKDAY = re.compile(r"\b(" + "|".join(sorted(WEEKDAYS, key=len, reverse=True)) + r")\b")
_RELATIVE = {"today": 0, "oggi": 0, "tomorrow": 1, "domani": 1}
_RELATIVE_RE = re.compile(r"\b(" + "|".join(_RELATIVE) + r")\b")
_NUMBER = r"(\d+(?:[.,]\d+)?)"
_PERCENT = re.compile(_NUMBER + r"\s*%")
_QTY = re.compile(_NUMBER + r"\s*(?:pcs|pc|pieces|piece|pezzi|pezzo|pz|units|unita)\b")
_HALF = re.compile(r"\b(?:half|meta)\b")


@dataclass(frozen=True)
class WhatIfSpec:
    """The planner's what-if: arrival date, and at most one of qty / fraction."""

    on: date
    qty: float | None = None
    fraction: float | None = None


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _next_on_or_after(month: int, day: int, as_of: date) -> date | None:
    found = _safe_date(as_of.year, month, day)
    if found is not None and found < as_of:
        found = _safe_date(as_of.year + 1, month, day)
    return found


def _with_year(year: str | None, month: int, day: int, as_of: date) -> date | None:
    if year:
        return _safe_date(int(year), month, day)
    return _next_on_or_after(month, day, as_of)


def _numeric_date(text: str, as_of: date) -> date | None:
    if m := _ISO.search(text):
        return _safe_date(int(m[1]), int(m[2]), int(m[3]))
    if m := _DMY.search(text):
        return _with_year(m[3], int(m[2]), int(m[1]), as_of)
    return None


def _named_date(text: str, as_of: date) -> date | None:
    for m in _DAY_MONTH.finditer(text):
        if m[2] in MONTHS:
            return _with_year(m[3], MONTHS[m[2]], int(m[1]), as_of)
    for m in _MONTH_DAY.finditer(text):
        if m[1] in MONTHS:
            return _with_year(m[3], MONTHS[m[1]], int(m[2]), as_of)
    if wd := _WEEKDAY.search(text):
        ahead = (WEEKDAYS[wd[1]] - as_of.weekday()) % 7 or 7
        return as_of + timedelta(days=ahead)
    if rel := _RELATIVE_RE.search(text):
        return as_of + timedelta(days=_RELATIVE[rel[1]])
    return None


def parse_date(text: str, as_of: date) -> date | None:
    """The first date found in `text` (see the module doc), or None."""
    norm = normalise(text)
    return _numeric_date(norm, as_of) or _named_date(norm, as_of)


def _number(raw: str) -> float:
    return float(raw.replace(",", "."))


def parse_share(text: str) -> tuple[float | None, float | None]:
    """(qty, fraction) found in `text`; at most one is set. A percent wins over `half`."""
    norm = normalise(text)
    if m := _QTY.search(norm):
        return _number(m[1]), None
    if m := _PERCENT.search(norm):
        return None, _number(m[1]) / 100
    if _HALF.search(norm):
        return None, HALF
    return None, None


def parse_what_if(question: str, as_of: date) -> WhatIfSpec | None:
    """The what-if of a free-text question; None when it names no date."""
    on = parse_date(question, as_of)
    if on is None:
        return None
    qty, fraction = parse_share(question)
    return WhatIfSpec(on=on, qty=qty, fraction=fraction)


def _first_qty(spec: WhatIfSpec, total: float) -> float:
    """The quantity arriving on the what-if date (capped to the whole; non-positive = whole)."""
    if spec.qty is not None and 0 < spec.qty < total:
        return spec.qty
    if spec.fraction is not None and 0 < spec.fraction < 1:
        return round(total * spec.fraction, QTY_DECIMALS)
    return total


def arrival_parts(spec: WhatIfSpec, current: ExpectedArrivalOutput) -> tuple[ArrivalPart, ...]:
    """The parts for `impact(arrivals=...)`, date order: the share on `spec.on`, the rest at the
    current expected arrival (its last part). One part when the share is the whole quantity or
    both dates are the same."""
    total = sum(p.qty for p in current.arrivals)
    first = _first_qty(spec, total)
    rest_on = current.arrivals[-1].on if current.arrivals else spec.on
    if first >= total or rest_on == spec.on:
        return (ArrivalPart(on=spec.on, qty=total),)
    rest = round(total - first, QTY_DECIMALS)
    parts = (ArrivalPart(on=spec.on, qty=first), ArrivalPart(on=rest_on, qty=rest))
    return tuple(sorted(parts, key=lambda p: p.on))
