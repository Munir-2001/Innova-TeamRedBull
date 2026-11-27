# Step 2 · Delay event: cleans each extracted line: dates, quantities, order number, partial split.
# Input -> output: V3Line + email date -> CleanLine.
# Called by: s02_delay_event/extract.py.
"""Per-line cleaning of a v3 reading, ported from silver's `build_delay_events.py` (Python part)
and `llm_v3.clean_date`.

- Dates outside [email − 30 d (365 d for old_date), email + 365 d] are nulled (`dates_nulled`).
- The new date is confirmed against the text: `explicit` (in the email), `explicit_pdf` (only in
  one of its own PDFs), `relative_ok`, `relative_recomputed` (a relative date in the text within
  7 days and no explicit date), `not_confirmed`, `not_in_text`, `none`. The date forms are those
  of `steps/shared/dates.py`, the same recogniser the PDF cleaning of step 01 uses. The store
  keeps `explicit_pdf`; Part A's `delay_events` has no such value and carries `explicit`
  (`contract_date_status`).
- Quoted dates (`quoted_dates` setting, 27 Nov): when the new part and the own PDFs do not confirm
  the date, an explicit date in the email's quoted / forwarded blocks (`llm_v3.quoted_blocks`)
  does: `explicit_quoted` in a block the supplier side wrote, `confirmed_quoted` in a block whose
  writer is unknown; a block Innova wrote never confirms. The new part always wins. Part A
  carries both as `explicit`; the line rows and the extraction store keep the detail.
- Date fallback (the builder's `LinkingConfig.date_fallback`): a line without a new date takes
  the first CONFIRMED of its split dates, the reading's proposed date, the other lines' one date.
- `qty_status`: whether the quantity appears in the text; `split_status`: partial split check.
- `parse_order`: (candidate years, number) from the order string.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from steps.s02_delay_event.llm_v3 import V3Line
from steps.shared.dates import explicit_dates, relative_dates

NULLS = frozenset({"", "null", "none", "n/a", "na", "-", "nan"})
# a date only in a quoted block, by the block's writer (an Innova block never confirms)
QUOTED_STATUS = {"supplier": "explicit_quoted", "unknown": "confirmed_quoted"}
CONFIRMED = frozenset(
    {"explicit", "explicit_pdf", "relative_ok", "relative_recomputed", *QUOTED_STATUS.values()}
)
# Part A's `delay_events.date_status` has no PDF or quoted value: such a date is `explicit` there,
# and the detail stays in the extraction store and the line rows (decisions 17 Nov, 27 Nov)
CONTRACT_DATE_STATUS = {
    "explicit_pdf": "explicit",
    **dict.fromkeys(QUOTED_STATUS.values(), "explicit"),
}
Quoted = Sequence[tuple[str, str]]  # (text, side) blocks of `llm_v3.quoted_blocks`


def contract_date_status(status: str | None) -> str | None:
    """The `date_status` value Part A's `delay_events` carries for a stored one."""
    return CONTRACT_DATE_STATUS.get(status, status) if status is not None else None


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


def date_status(
    new_d: date | None, text: str, ed: date, pdf_text: str = "", quoted: Quoted = ()
) -> tuple[date | None, str]:
    """Confirm the model's new date against the email (`text`) and its own PDFs (`pdf_text`):
    `explicit` = written in the email, `explicit_pdf` = only in a PDF (a confirmation lists
    every line's dates, the old ones too, so the pilot measures this status apart). A near
    relative date is recomputed. Only when none of these holds, an explicit date in a quoted
    block (`quoted`, empty = off) confirms it (`QUOTED_STATUS`): the new part always wins."""
    if not new_d:
        return new_d, "none"
    exp, exp_pdf = explicit_dates(text, ed), explicit_dates(pdf_text, ed)
    rel = relative_dates(text + "\n" + pdf_text, ed)
    if new_d in exp:
        return new_d, "explicit"
    if new_d in exp_pdf:
        return new_d, "explicit_pdf"
    if new_d in rel:
        return new_d, "relative_ok"
    if rel:
        near = min(rel, key=lambda x: abs((x - new_d).days))
        if abs((near - new_d).days) <= 7 and not exp and not exp_pdf:
            return near, "relative_recomputed"
    in_quote = _quoted_status(new_d, quoted, ed)
    if in_quote:
        return new_d, in_quote
    return new_d, "not_confirmed" if rel else "not_in_text"


def _quoted_status(new_d: date, quoted: Quoted, ed: date) -> str | None:
    """The status of a date written in a quoted block: a supplier-side block first, then one of
    unknown writer; None when only Innova's blocks (or none) have it."""
    for side, status in QUOTED_STATUS.items():
        if any(s == side and new_d in explicit_dates(text, ed) for text, s in quoted):
            return status
    return None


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


def fallback_date(
    values: Sequence[str | None], ed: date, text: str, pdf_text: str = "", quoted: Quoted = ()
) -> tuple[date | None, str]:
    """The first of `values` that is a date in the cleaning window and that the email or its PDF
    confirms (`date_status` in CONFIRMED); (None, "none") when there is none. An unconfirmed
    candidate is skipped, never used."""
    for value in values:
        candidate, _ = clean_date(value, ed)
        if candidate is None:
            continue
        confirmed, status = date_status(candidate, text, ed, pdf_text, quoted)
        if status in CONFIRMED:
            return confirmed, status
    return None, "none"


def clean_line(
    line_no: int,
    line: V3Line,
    ed: date,
    text: str,
    pdf_text: str = "",
    *,
    fallback: Sequence[str | None] | None = None,
    quoted: Quoted = (),
) -> tuple[CleanLine, int]:
    """Clean one model line against the email text and its own PDFs' text. Returns (line,
    dates nulled).

    `fallback` (None = off): when the model gave no new date, the line takes the first
    confirmed date of its split's later date, its earlier date, then these values (the
    reading's proposed date, the date the other lines agree on). `new_date_model` stays
    None, so a fallback date can be told apart. `quoted` (empty = off): the email's quoted
    blocks, which confirm a date the new part and the PDFs do not (`date_status`)."""
    nulled = 0
    dates: dict[str, date | None] = {}
    for key in ("old_date", "new_date", "date_now", "date_later"):
        dates[key], flag = clean_date(
            getattr(line, key), ed, back_days=365 if key == "old_date" else 30
        )
        nulled += flag
    new_c, status = date_status(dates["new_date"], text, ed, pdf_text, quoted)
    if new_c is None and fallback is not None:
        new_c, status = fallback_date(
            (line.date_later, line.date_now, *fallback), ed, text, pdf_text, quoted
        )
    qty = line.quantity
    in_text = qty is not None and num_in_text(text + "\n" + pdf_text, qty)
    qty_status = "none" if qty is None else ("in_text" if in_text else "not_in_text")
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
