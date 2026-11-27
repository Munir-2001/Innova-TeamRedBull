# Step 3 · PO line: deterministic fixes of a reading before it is linked (no LLM).
# Input -> output: email text + reading + package index + sender accounts -> a reading with
#   the items the text names, or a rule reading of a reply's quoted supplier block.
# Called by: s03_po_line/delay_events.py (`text_items`, `quoted_reader`, `multi_items`,
#   `misfiled_dates` settings).
"""No-LLM reading fixes measured on the dev set (devset50 step 2, 25 Nov). All read only
the email itself and the package as known at the email date.

- `text_items`: when no line of a supplier's reading names a catalogue item, the reading takes
  one line per catalogue item that the email (subject, new part, own PDFs) names AND that is on
  a PO line of the sender's supplier open at the email date (ordered on or before it, not fully
  received before it), at most `MAX_TEXT_ITEMS`. The other fields of each line are copied from
  the reading's lines in order (the first one when there are more items than lines).
- `quoted_reading`: an own-domain reply that has no reading and whose parent is not in the
  mailbox (the supplier's email is missing) is read on its quoted block: the catalogue items it
  names, its first order reference (`YY/N`, else an order word + number) and the promised date:
  the first date after a date-change cue, else the latest date, within
  [email − 7 d, email + 200 d]. `date_kind` is ship / arrival from the words used.

- `multi_items` (planner cases v3, 26 Nov): one reading line per item. The email (subject,
  FULL body with its forwarded / quoted copies, own PDFs) names catalogue items open at the
  sender's supplier at the email date, at most `max_items` of them. Lines whose item is a
  catalogue item stay; lines without one are replaced; every named item not on a line gets a
  copy of the template line (the first line without a catalogue item, else the first line)
  with the date / quantity written right after its code on the same text line. A date counts
  only when after the email date. With `require_value`, an item is added only when such a
  date or quantity is there.

- `misfiled_new_date` (27 Nov, `misfiled_dates`): a line of a reading labelled a solicitation
  with an old date after the email date and no new / split date: the model filed the
  supplier's new date as the old one (dev D03, D34). The builder moves it only for a supplier
  sender, when the email confirms the date and it is after the linked line's current promise.

The dates of a quoted reading are confirmed as any other: against the reply's NEW part, so a
date written only in the quoted block gives no event (confirming it on the quoted block is a
separate, held change).
"""

import re
from collections.abc import Iterable, Sequence
from datetime import date, timedelta

from steps.s02_delay_event.llm_v3 import QUOTE_HEADER, V3Line, V3Reading
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.dates import DAY_MONTH, NUMERIC

MAX_TEXT_ITEMS = 8
_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9.\-_/]{3,30}")
# the quoted message's own header lines (From:, Sent:, Subject:, ...), skipped
_HEADER = re.compile(
    r"^\s*\*?(da|from|inviato|sent|a|to|cc|oggetto|subject|data|date|mittente|von|an|betreff"
    r"|gesendet)\*?\s*:",
    re.I,
)
_YY_N = re.compile(r"\b(?:20)?(2\d)\s*/\s*(\d{3,6})\b")
_ORDER_WORD = re.compile(
    r"\b(?:ordine|ordini|order|orders|ord|odv|oda|po|vs\.?\s?ord\w*|rif\.?)\b\W{0,8}"
    r"(?:n\.?|nr\.?|no\.?|n°|num\w*|number|#)?\W{0,4}(\d{3,6})\b",
    re.I,
)
_CHANGE = re.compile(
    r"(nuova data|posticip|slitt|ritard|delay|postpon|consegna prevista|new date|entro|by"
    r"|disponibil|pronta|ready|spedi|ship|consegn|deliver|arriv|settimana|week)",
    re.I,
)
_SHIP = re.compile(
    r"\b(spedi\w*|ship\w*|etd|carico|caricat\w*|loading|ritiro|pick ?up|pronta|pronto|ready"
    r"|partenza|dispatch\w*|ex ?works|exw|resa)\b",
    re.I,
)
_ARRIVAL = re.compile(
    r"\b(consegna\w*|deliver\w*|arriv\w*|eta|presso di voi|at your|in house|da voi)\b", re.I
)
_CUE_WINDOW = 80  # characters after a date-change cue where its date is looked for
_BACK_DAYS, _AHEAD_DAYS = 7, 200


def tokens(text: str) -> set[str]:
    """Code-like tokens of `text`, upper-cased, without trailing separators."""
    return {t.strip(".-_/") for t in _TOKEN.findall((text or "").upper())}


def _open_at(po: PoLine, sent: date) -> bool:
    return (
        po.d_order is not None
        and po.d_order <= sent
        and (po.d_received is None or po.d_received >= sent)
    )


class OpenItems:
    """Items on the open PO lines of a supplier at a date, from the package index (built once
    per run: the index never changes)."""

    def __init__(self, index: PackageIndex) -> None:
        self._by_supplier: dict[str, list[PoLine]] = {}
        for lines in index.by_item.values():
            for po in lines:
                self._by_supplier.setdefault(po.supplier, []).append(po)

    def items(self, accounts: Iterable[str], sent: date) -> set[str]:
        return {
            po.item
            for account in accounts
            for po in self._by_supplier.get(account, ())
            if _open_at(po, sent)
        }


def text_items(
    reading: V3Reading,
    text: str,
    index: PackageIndex,
    open_items: OpenItems,
    accounts: frozenset[str],
    sent: date,
) -> list[V3Line] | None:
    """The reading's lines with the items the text names (see the module doc), or None when
    the fix does not apply (a line names a catalogue item, no sender account, no line, or no
    such item in the text)."""
    if not accounts or not reading.lines:
        return None
    if any(index.fix_item(_item(line))[0] in index.catalogue for line in reading.lines):
        return None
    named = sorted(tokens(text) & index.catalogue.keys() & open_items.items(accounts, sent))
    if not named:
        return None
    base = reading.lines
    return [
        (base[k] if k < len(base) else base[0]).model_copy(update={"item_code": item})
        for k, item in enumerate(named[:MAX_TEXT_ITEMS])
    ]


# a quantity right after a code: "<code> qty 120", "<code> 120 pz", "<code>  n. 50"
_QTY = re.compile(
    r"^\W{0,6}(?:q\.?t[àay]?\.?|qty|quantit\w*|pz\.?|nr\.?|n\.)?\s*[:=]?\s*(\d{1,3}(?:[.\s]\d{3})+|\d{1,6})"
    r"(?:,\d+)?\s*(?:pz|pcs?|pezzi|nr|units?|st|ea)?\b",
    re.I,
)
_NEAR = 120  # characters after a code where its own date / quantity is looked for


def near_values(text: str, code: str, sent: date) -> tuple[date | None, float | None]:
    """The first date (within [sent − 7 d, sent + 200 d]) and a quantity written right after
    `code` on its own text line (at most `_NEAR` characters), at the first occurrence that has
    either."""
    pattern = re.compile(r"(?<![A-Z0-9])" + re.escape(code) + r"(?![A-Z0-9])")
    for m in pattern.finditer(text.upper()):
        seg = text[m.end() : m.end() + _NEAR].split("\n", 1)[0]
        dated = _dates(seg, sent)
        when = dated[0][1] if dated else None
        qty = None
        mq = _QTY.match(seg)
        # a date right after the code ("<code>: 20/06/2025") is not a quantity
        if mq and not NUMERIC.match(seg, mq.start(1)) and not DAY_MONTH.match(seg, mq.start(1)):
            qty = float(re.sub(r"[.\s]", "", mq[1]))
        if when or qty:
            return when, qty
    return None, None


def multi_items(
    reading: V3Reading,
    text: str,
    numbers: Sequence[int],
    index: PackageIndex,
    open_items: OpenItems,
    accounts: frozenset[str],
    sent: date,
    *,
    max_items: int,
    require_value: bool,
) -> tuple[list[V3Line], tuple[int, ...]] | None:
    """The reading's lines with one line per named item and their line numbers (see the
    module doc), or None when the fix does not apply. `text` is the full email text and
    `numbers` the reading's line numbers; replaced lines give their numbers first, then new
    numbers follow the largest one, so an event key never moves to another line."""
    if not accounts:
        return None
    named = sorted(tokens(text) & index.catalogue.keys() & open_items.items(accounts, sent))
    if not named or len(named) > max_items:
        return None
    lines = reading.lines
    fixed = [index.fix_item(_item(line))[0] for line in lines]
    have = {f for f in fixed if f in index.catalogue}
    missing = [item for item in named if item not in have]
    if not missing:
        return None
    if lines:
        first_free = next((k for k, f in enumerate(fixed) if f not in index.catalogue), 0)
        template = lines[first_free]
    else:  # a reading without lines: the email-level proposed date
        template = V3Line(new_date=reading.proposed_date)
    keep = [k for k, f in enumerate(fixed) if f in index.catalogue]
    new = [lines[k] for k in keep]
    new_numbers = [numbers[k] for k in keep]
    free = [numbers[k] for k in range(len(lines)) if k not in keep]
    top = max(numbers, default=0)
    added = 0
    for item in missing:
        when, qty = near_values(text, item, sent)
        if when is not None and when <= sent:
            when = None  # a date on or before the email is not the new promise
        if require_value and when is None and qty is None:
            continue
        update: dict[str, object] = {"item_code": item}
        if when is not None:
            update.update(
                new_date=when.isoformat(),
                qty_now=None,
                date_now=None,
                qty_later=None,
                date_later=None,
            )
        if qty is not None:
            update["quantity"] = qty
        new.append(template.model_copy(update=update))
        if free:
            new_numbers.append(free.pop(0))
        else:
            top += 1
            new_numbers.append(top)
        added += 1
    if not added:
        return None
    return new, tuple(new_numbers)


def misfiled_new_date(line: V3Line, event_type: str, sent: date) -> V3Line | None:
    """`misfiled_dates`: the line with its old date moved to the new date, or None. Only for a
    reading labelled a solicitation (the model's sign that it took the supplier's date for the
    one Innova asked for), a line without any new or split date, and an old date after the
    email date: a supplier writing a future date is promising it. The caller checks the sender
    (a supplier), the date in the email and the linked line's current promise."""
    if event_type != "solicitation" or not line.old_date:
        return None
    if line.new_date or line.date_now or line.date_later:
        return None
    try:
        old = date.fromisoformat(line.old_date.strip()[:10])
    except ValueError:
        return None
    if old <= sent:
        return None
    return line.model_copy(update={"new_date": line.old_date, "old_date": None})


def _item(line: V3Line) -> str | None:
    code = (line.item_code or "").strip().upper()
    return code or None


def line_numbers(old: Sequence[int], n: int) -> tuple[int, ...]:
    """Line numbers for `n` lines that replace lines numbered `old`: the old numbers first,
    then numbers after the largest one, so an event key never moves to another line."""
    top = max(old, default=0)
    return tuple(old[:n]) + tuple(range(top + 1, top + 1 + max(0, n - len(old))))


def quoted_block(body: str | None) -> str:
    """The quoted message of a reply (from the first quote header or '>' line), without its
    '>' marks and its own header lines; '' when the email quotes nothing."""
    lines = (body or "").replace("\r\n", "\n").split("\n")
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if QUOTE_HEADER.match(line.strip()) or line.strip().startswith(">")
        ),
        None,
    )
    if start is None:
        return ""
    quoted = [re.sub(r"^\s*>+\s?", "", line) for line in lines[start:]]
    i = 0
    while i < len(quoted) and (
        not quoted[i].strip() or _HEADER.match(quoted[i]) or QUOTE_HEADER.match(quoted[i].strip())
    ):
        i += 1
    return "\n".join(quoted[i:]).strip()


def _dates(text: str, sent: date) -> list[tuple[int, date]]:
    """(position, date) of the numeric dates of `text` within [sent − 7 d, sent + 200 d]; a
    day/month without a year is this year's or, when that is out of the window, next year's."""
    low, high = sent - timedelta(days=_BACK_DAYS), sent + timedelta(days=_AHEAD_DAYS)
    found: list[tuple[int, date]] = []
    for m in NUMERIC.finditer(text):
        year = int(m[3]) + 2000 if int(m[3]) < 100 else int(m[3])
        found += [(m.start(), d) for d in _valid(year, int(m[2]), int(m[1])) if low <= d <= high]
    for m in DAY_MONTH.finditer(text):
        for year in (sent.year, sent.year + 1):
            hits = [d for d in _valid(year, int(m[2]), int(m[1])) if low <= d <= high]
            if hits:
                found.append((m.start(), hits[0]))
                break
    return sorted(found)


def _valid(year: int, month: int, day: int) -> list[date]:
    try:
        return [date(year, month, day)]
    except ValueError:  # 31/02 or a code fragment: not a date
        return []


def _promised(text: str, sent: date) -> date | None:
    dated = _dates(text, sent)
    for cue in _CHANGE.finditer(text):
        after = [d for pos, d in dated if cue.end() <= pos <= cue.end() + _CUE_WINDOW]
        if after:
            return after[0]
    return max((d for _, d in dated), default=None)


def _order(text: str) -> str | None:
    full = sorted((int(m[1]), int(m[2])) for m in _YY_N.finditer(text))
    if full:
        return f"{full[0][0]:02d}/{full[0][1]}"
    bare = sorted(int(m[1]) for m in _ORDER_WORD.finditer(text))
    return str(bare[0]) if bare else None


def quoted_reading(body: str | None, catalogue: Iterable[str], sent: date) -> V3Reading | None:
    """A rule reading of the reply's quoted supplier block (see the module doc), or None when
    the block names no catalogue item and no order."""
    block = quoted_block(body)
    if not block:
        return None
    items: list[str | None] = [*sorted(tokens(block) & set(catalogue))[:MAX_TEXT_ITEMS]]
    order = _order(block)
    if not items and order is None:
        return None
    new = _promised(block, sent)
    if _SHIP.search(block) and not _ARRIVAL.search(block):
        kind = "ship"
    else:
        kind = "arrival" if _ARRIVAL.search(block) else "unknown"
    lines = [
        {
            "item_code": item,
            "order_number": order,
            "new_date": new.isoformat() if new else None,
            "date_kind": kind,
        }
        for item in items or [None]  # no item named: one line for the order
    ]
    return V3Reading.model_validate(
        {
            "event_type": "new_delivery_date",
            "sender_role": "supplier",
            "affects_delivery": True,
            "reason_category": "none",
            "reason_summary": "",
            "order_numbers": [order] if order else [],
            "supplier_refs": [],
            "lines": lines,
            "proposed_date": None,
            "confidence": "medium",
        }
    )
