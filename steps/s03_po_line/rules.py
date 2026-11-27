# Step 3 · PO line: finds the purchase orders an email quotes by number (rule links).
# Input -> output: email text + the sender's supplier accounts + package po_lines -> order links.
# Called by: the delay-event builder (plan-app-email-pipeline.md, S6; not wired yet).
"""Rule links: purchase orders quoted by number in the email text, ported from silver's
`relink_emails.py` (rules R1–R3; regexes rewritten, same meaning).

- `order_number_date` (high): order word + number + "del / of / dated" + a date. The order is
  (year of the date, number) and its earliest `d_order` is within `order_date_tolerance_days` of
  the quoted date. No window and no sender check: the date already pins the order.
- `po_yy_format`: `YY/N` that is not part of a date (`25/12/2025` is not order 12). Only years
  the package's orders carry are read, so the range follows the data. With the sender's accounts,
  the one order of those accounts is high; without them (unknown sender or forwarder), only a
  unique order links, medium.
- `order_word_number`: order word + 3–5 digit number, years sent ±1. With the sender's accounts,
  the order of those accounts closest to the email (by `d_order`) links, low when several match,
  else medium. Without accounts, only a unique order links: medium, low for a forwarder.

An order matched by several rules keeps the strongest (R1 > R2 > R3). R2 and R3 keep an order
only inside the window: its earliest `d_order` ≤ sent + `rule_window_before_days`, and its end ≥
sent − `rule_window_after_days`. The end is the latest of its lines' ends:
- `strict` (the app): `d_received` when it is on or before the send date; a line still open at
  the send date ends no earlier than the send date (`max(d_original, sent)`).
  Nothing after the email and no final value is read.
- `silver`: `coalesce(d_received, d_due, d_original)`, as silver's script. `d_due` is the final
  current date and `d_received` may be after the email (hindsight); the replay uses this mode
  only to measure the difference. A line without `d_due` falls through to `d_original`.

Not ported here: silver's R4 (`supplier_item_open`, no script produces it), R5 (thread
inheritance, needs earlier emails: S6), silver's typed list of intermediary tags (forwarders come
from the sender map, S4, as `is_forwarder`) and the item codes silver lists next to a link.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Literal

from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.nightly.config import LinkingConfig

Mode = Literal["strict", "silver"]

# Silver reads only the head of subject + body; quoted history below it adds noise, not orders.

_NUMBER_MARK = r"(?:n\.?|nr\.?|no\.?|num(?:ero)?\.?|#|°)?"
_RE_NUMBER_DATE = re.compile(
    r"\b(?:ordine|order|ord\.?|oda|p\.?o\.?)\s*(?:d'acquisto\s*)?"
    + _NUMBER_MARK
    + r"\s*[:.]?\s*0*(\d{1,6})\s+(?:del|dd\.?|of|dated)\s+(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})",
    re.IGNORECASE,
)
_ORDER_WORDS = (
    r"ordin[ei]",
    r"order",
    r"ord\.?",
    r"oda",
    r"o\.d\.a\.?",
    r"p\.?o\.?",
    r"purchase order",
    r"vs\.?\s*ord(?:ine)?\.?",
    r"ns\.?\s*ord(?:ine)?\.?",
    r"conferma(?:\s+d')?\s*ordine",
    r"rif\.?\s*ord(?:ine)?\.?",
)
# `(?!\s*/)`: "order 1234/5" is a number with a suffix, not order 1234.
_RE_WORD_NUMBER = re.compile(
    r"\b(?:" + "|".join(_ORDER_WORDS) + r")\s*" + _NUMBER_MARK + r"\s*[:.]?\s*(\d{3,5})\b(?!\s*/)",
    re.IGNORECASE,
)

_WHITESPACE = re.compile(r"\s+")

PRIORITY = {"order_number_date": 1, "po_yy_format": 2, "order_word_number": 3}

Scan = tuple[list[tuple[str, ...]], list[tuple[str, ...]], list[str]]
"""What the three patterns find in a text: (number + date), (YY/N), (order word + number)."""
SCAN_MEMO_SIZE = 100_000
_scans: dict[tuple[bytes, frozenset[int]], Scan] = {}


@dataclass(frozen=True)
class RuleLink:
    a: str
    s: str
    n: str
    method: str
    confidence: str


@dataclass(frozen=True)
class _Order:
    a: str
    s: str
    n: str
    suppliers: frozenset[str]
    d_order: date | None  # earliest over the order's lines
    lines: tuple[PoLine, ...]


@lru_cache(maxsize=32)
def _yy_n_pattern(years: frozenset[int]) -> re.Pattern[str] | None:
    """`YY/N` for the two-digit years in `years`; not preceded by a digit, `/` or `.` and not
    followed by a further `/ . -` + digit, so the day/month of a date never reads as an order."""
    yy = sorted({f"{y % 100:02d}" for y in years if 2000 <= y <= 2099})
    if not yy:
        return None
    return re.compile(r"(?<![\d/.])(" + "|".join(yy) + r")\s*/\s*0*(\d{1,5})\b(?!\s*[/.-]\s*\d)")


def _orders(index: PackageIndex, year: int, number: int) -> list[_Order]:
    """The orders `(year, number)`, one per series `s`."""
    by_series: dict[str, list[PoLine]] = {}
    for line in index.by_order.get((str(year), number), ()):
        by_series.setdefault(line.s, []).append(line)
    out = []
    for lines in by_series.values():
        first = lines[0]
        ordered = [p.d_order for p in lines if p.d_order is not None]
        out.append(
            _Order(
                a=first.a,
                s=first.s,
                n=first.n,
                suppliers=frozenset(p.supplier for p in lines),
                d_order=min(ordered) if ordered else None,
                lines=tuple(lines),
            )
        )
    return out


def _line_end(po: PoLine, sent: date, mode: Mode) -> date | None:
    if mode == "silver":
        return po.d_received or po.d_due or po.d_original
    if po.d_received is not None and po.d_received <= sent:
        return po.d_received
    # Not received by the email date: the line is still open then, so it is alive at least until
    # `sent`. Ending it on d_original would drop exactly the lines most overdue.
    return max(po.d_original, sent) if po.d_original is not None else sent


def _in_window(order: _Order, sent: date, cfg: LinkingConfig, mode: Mode) -> bool:
    if order.d_order is not None and order.d_order > sent + timedelta(
        days=cfg.rule_window_before_days
    ):
        return False
    ends = [e for e in (_line_end(p, sent, mode) for p in order.lines) if e is not None]
    return not ends or max(ends) >= sent - timedelta(days=cfg.rule_window_after_days)


def _mine(orders: Iterable[_Order], accounts: frozenset[str]) -> list[_Order]:
    return [o for o in orders if o.suppliers & accounts]


def _scan(text: str, chars: int, years: frozenset[int]) -> Scan:
    """The pattern matches of the text's head, memoised per (text, years): the same email is
    read again on every later day of a store simulation (each day rebuilds the delay events from
    all mail sent by then), and the regexes were about half of that. Keyed by the head's sha256,
    not the text, so the memo stays small; it is cleared when full. Copies are returned."""
    head = text[:chars]
    key = (hashlib.sha256(head.encode("utf-8", "surrogatepass")).digest(), years)
    found = _scans.get(key)
    if found is None:
        # whitespace runs become one space after the cut: the patterns' adjacent `\s*` backtrack
        # cubically on a long run (order word + 1,600 whitespace characters: 17 s); one space
        # reads the same as any run for every pattern here
        flat = _WHITESPACE.sub(" ", head)
        yy_n = _yy_n_pattern(years)
        found = (
            _RE_NUMBER_DATE.findall(flat),
            yy_n.findall(flat) if yy_n else [],
            _RE_WORD_NUMBER.findall(flat),
        )
        if len(_scans) >= SCAN_MEMO_SIZE:
            _scans.clear()
        _scans[key] = found
    return list(found[0]), list(found[1]), list(found[2])


def rule_links(
    text: str,
    sent: date,
    accounts: frozenset[str] | None,
    is_forwarder: bool,
    index: PackageIndex,
    cfg: LinkingConfig,
    *,
    mode: Mode = "strict",
) -> list[RuleLink]:
    """The orders `text` (subject + newline + body) quotes, one link per order, strongest rule
    first. `accounts` are the sender's supplier accounts (None or empty: unknown); a forwarder's
    accounts are ignored, since it writes about other suppliers' orders."""
    if mode not in ("strict", "silver"):
        raise ValueError(f"unknown mode {mode!r}")
    number_dates, yy_numbers, word_numbers = _scan(text, cfg.rule_text_chars, index.years)
    own = None if is_forwarder or not accounts else accounts
    found: dict[tuple[str, str, str], tuple[int, str, str]] = {}

    def add(order: _Order, method: str, confidence: str) -> None:
        key, prio = (order.a, order.s, order.n), PRIORITY[method]
        if key not in found or found[key][0] > prio:
            found[key] = (prio, method, confidence)

    for number, day, month, year_text in number_dates:
        year = int(year_text)
        year += 2000 if year < 100 else 0
        try:
            quoted = date(year, int(month), int(day))
        except ValueError:  # not a calendar date, so not an order date either
            continue
        for order in _orders(index, year, int(number)):
            if order.d_order is not None and (
                abs((order.d_order - quoted).days) <= cfg.order_date_tolerance_days
            ):
                add(order, "order_number_date", "high")

    for yy, number in yy_numbers:
        orders = [
            o for o in _orders(index, 2000 + int(yy), int(number)) if _in_window(o, sent, cfg, mode)
        ]
        if own is not None:
            mine = _mine(orders, own)
            if len(mine) == 1:
                add(mine[0], "po_yy_format", "high")
        elif len(orders) == 1:
            add(orders[0], "po_yy_format", "medium")

    for number in word_numbers:
        orders = [
            o
            for year in (sent.year, sent.year - 1, sent.year + 1)
            for o in _orders(index, year, int(number))
            if _in_window(o, sent, cfg, mode)
        ]
        if own is not None:
            mine = _mine(orders, own)
            if mine:
                mine.sort(key=lambda o: (abs(((o.d_order or sent) - sent).days), o.a, o.s))
                add(mine[0], "order_word_number", "low" if len(mine) > 1 else "medium")
        elif len(orders) == 1:
            add(orders[0], "order_word_number", "low" if is_forwarder else "medium")

    ranked = sorted(found.items(), key=lambda kv: (kv[1][0], kv[0]))
    return [RuleLink(a, s, n, method, conf) for (a, s, n), (_, method, conf) in ranked]
