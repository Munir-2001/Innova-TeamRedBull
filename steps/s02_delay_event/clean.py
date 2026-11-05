# Step 2 · Delay event: cleans each extracted line: dates, quantities, order number, partial split.
# Input -> output: V3Line + email date -> CleanLine.
# Called by: s02_delay_event/extract.py.
"""Per-line cleaning of a v3 reading, ported from silver's `build_delay_events.py` (Python part)
and `llm_v3.clean_date`.

- Dates outside [email − 30 d (365 d for old_date), email + 365 d] are nulled (`dates_nulled`).
- The new date is confirmed against the text: `explicit`, `relative_ok`, `relative_recomputed`
  (a relative date in the text within 7 days and no explicit date), `not_confirmed`,
  `not_in_text`, `none`.
- `qty_status`: whether the quantity appears in the text; `split_status`: partial split check.
- `parse_order`: (candidate years, number) from the order string.
"""

import contextlib
import re
from dataclasses import dataclass
from datetime import date, timedelta

from steps.s02_delay_event.llm_v3 import V3Line

MONTHS = {
    m: i + 1
    for names in (
        "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
        "dicembre",
        "january february march april may june july august september october november december",
    )
    for i, m in enumerate(names.split())
}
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
NULLS = frozenset({"", "null", "none", "n/a", "na", "-", "nan"})
CONFIRMED = frozenset({"explicit", "relative_ok", "relative_recomputed"})


def clean_date(value: str | None, email_d: date, back_days: int = 30) -> tuple[date | None, int]:
    """ISO date within [email − back_days, email + 365 d], else None. Returns (date, nulled)."""
    if not value:
        return None, 0
    try:
        parsed = date.fromisoformat(str(value)[:10])
    except ValueError:
        return None, 1
    if email_d - timedelta(days=back_days) <= parsed <= email_d + timedelta(days=365):
        return parsed, 0
    return None, 1


def _add(out: set[date], year: int, month: int, day: int) -> None:
    with contextlib.suppress(ValueError):  # not a calendar date
        out.add(date(year, month, day))


def explicit_dates(text: str, ed: date) -> set[date]:
    out: set[date] = set()
    for d, m, y in re.findall(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\b", text):
        year = int(y) + 2000 if int(y) < 100 else int(y)
        _add(out, year, int(m), int(d))
    for d, m in re.findall(r"\b(\d{1,2})[/.](\d{1,2})\b(?![/.]\d)", text):
        for year in (ed.year, ed.year + 1):
            _add(out, year, int(m), int(d))
    for d, month_name, y in re.findall(r"\b(\d{1,2})\s+([a-z]+)\s*(\d{4})?", text.lower()):
        if month_name in MONTHS:
            for year in [int(y)] if y else [ed.year, ed.year + 1]:
                _add(out, year, MONTHS[month_name], int(d))
    for y, m, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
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
    for wk in re.findall(r"(?:settimana|sett\.?|week|wk|kw|cw)\s*n?\.?\s*(\d{1,2})\b", tl):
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


def num_in_text(text: str, value: float | None) -> bool:
    if value is None:
        return False
    v = float(value)
    forms = {str(v), str(v).replace(".", ",")}
    if v == int(v):
        i = int(v)
        forms |= {str(i), f"{i:,}".replace(",", "."), f"{i:,}"}
    return any(re.search(r"(?<![\d.,])" + re.escape(f) + r"(?!\d)", text) for f in forms)


def clean_str(value: str | None) -> str | None:
    return None if value is None or str(value).strip().lower() in NULLS else str(value).strip()


def parse_order(value: str | None, ed: date) -> tuple[list[int], int] | None:
    """(candidate years, number) from the order string; None if no usable number."""
    if not value:
        return None
    m = re.search(r"\b(\d{2})\s*/\s*0*(\d{1,6})\b", value)
    if m and int(m.group(1)) >= 20:
        return [2000 + int(m.group(1))], int(m.group(2))
    m = re.search(
        r"(?:^|\D)0*(\d{1,5})(?:\s*del\s*\d{1,2}[/.]\d{1,2}[/.](\d{2,4}))?\s*$", value.strip()
    )
    if m:
        if m.group(2):
            year = int(m.group(2))
            return [year + 2000 if year < 100 else year], int(m.group(1))
        return [ed.year, ed.year - 1], int(m.group(1))
    return None


def date_status(new_d: date | None, text: str, ed: date) -> tuple[date | None, str]:
    """Confirm the model's new date against the text; recompute a near relative date."""
    if not new_d:
        return new_d, "none"
    exp, rel = explicit_dates(text, ed), relative_dates(text, ed)
    if new_d in exp:
        return new_d, "explicit"
    if new_d in rel:
        return new_d, "relative_ok"
    if rel:
        near = min(rel, key=lambda x: abs((x - new_d).days))
        if abs((near - new_d).days) <= 7 and not exp:
            return near, "relative_recomputed"
        return new_d, "not_confirmed"
    return new_d, "not_in_text"


@dataclass(frozen=True)
class CleanLine:
    """One extracted line, cleaned (the store's `extract_lines` row, without ids)."""

    line_no: int
    order_number_raw: str | None
    order_number: str | None
    order_n: int | None
    order_years: str | None
    item: str | None
    supplier_item_code: str | None
    quantity: float | None
    unit: str | None
    qty_status: str
    old_date: date | None
    new_date_model: date | None
    new_date: date | None
    date_status: str
    new_date_weekend: bool
    date_kind: str
    qty_now: float | None
    date_now: date | None
    qty_later: float | None
    date_later: date | None
    split_status: str

    @property
    def date_confirmed(self) -> bool:
        return self.new_date is not None and self.date_status in CONFIRMED


def split_status(
    quantity: float | None,
    qty_now: float | None,
    date_now: date | None,
    qty_later: float | None,
    date_later: date | None,
) -> tuple[str, float | None, date | None]:
    """Partial split check; drops copies of the normal delivery. Returns (status, qn, dn)."""
    if all(v is None for v in (qty_now, date_now, qty_later, date_later)):
        return "none", qty_now, date_now
    if qty_later is None and date_later is None and (qty_now is None or qty_now == quantity):
        return "copy_removed", None, None
    if (qty_now is not None or date_now is not None) and (
        qty_later is not None or date_later is not None
    ):
        return "split", qty_now, date_now
    return "partial_fields", qty_now, date_now


def clean_line(line_no: int, line: V3Line, ed: date, text: str) -> tuple[CleanLine, int]:
    """Clean one model line against the email text. Returns (line, dates nulled)."""
    nulled = 0
    dates: dict[str, date | None] = {}
    for key in ("old_date", "new_date", "date_now", "date_later"):
        dates[key], flag = clean_date(
            getattr(line, key), ed, back_days=365 if key == "old_date" else 30
        )
        nulled += flag
    new_c, status = date_status(dates["new_date"], text, ed)
    qty = line.quantity
    qty_status = "none" if qty is None else ("in_text" if num_in_text(text, qty) else "not_in_text")
    split, qn, dn = split_status(
        qty, line.qty_now, dates["date_now"], line.qty_later, dates["date_later"]
    )
    order_c = clean_str(line.order_number)
    po = parse_order(order_c, ed)
    item = line.item_code.strip().upper() if line.item_code and line.item_code.strip() else None
    cleaned = CleanLine(
        line_no=line_no,
        order_number_raw=line.order_number,
        order_number=order_c,
        order_n=po[1] if po else None,
        order_years=",".join(map(str, po[0])) if po else None,
        item=item,
        supplier_item_code=line.supplier_item_code,
        quantity=qty,
        unit=clean_str(line.unit),
        qty_status=qty_status,
        old_date=dates["old_date"],
        new_date_model=dates["new_date"],
        new_date=new_c,
        date_status=status,
        new_date_weekend=bool(new_c and new_c.weekday() >= 5),
        date_kind=line.date_kind,
        qty_now=qn,
        date_now=dn,
        qty_later=line.qty_later,
        date_later=dates["date_later"],
        split_status=split,
    )
    return cleaned, nulled
