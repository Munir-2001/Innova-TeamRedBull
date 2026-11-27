# Step 3 · PO line: finds and ranks the PO lines an extracted email line may be about.
# Input -> output: cleaned line + package po_lines (+ sender accounts, rule / thread links) ->
#   ranked candidates, quantity scope.
# Called by: s02_delay_event/extract.py; the delay-event builder (plan S6).
"""Link candidates: the PO lines one extracted line may talk about, from the contract package.

Port of silver's `build_delay_events.py` steps 1–2 and the quantity scope, limited to what the
package holds (`docs/reference/nightly.md`, gaps):
- item fix: `supplier_code_map` (the sender's supplier code → our item, learned from EARLIER
  readings only), then `catalogue_prefix` and `unique_extension` against `item_master`;
- candidates: same item, ordered on or before email + `candidate_window_days`, not fully
  received before the email;
- levels, best first (silver's 6):
  1. `llm_order+rule_link`: the LLM's order number and a rule link point to the same order;
  2. `llm_order`: order number and year match;
  3. `rule_link` / `thread_link` / `supplier_item_qty`: a rule link of this email, a link of an
     earlier email of the thread, or the sender's supplier with the same quantity;
  4. `supplier_item_unique` | `supplier_item_multi`: the PO supplier is one of the sender's;
  5. `item_main_supplier_*`: the PO supplier is the item's main or second supplier;
  6. `item_any_supplier_*`;
  a PO entered after the email ranks last (+`AFTER_EMAIL_PENALTY`) unless the order number
  matches. The sender's supplier ranks; it never filters. Within a level, a line whose
  original date is more than `stale_line_days` before the email (a forgotten residual) ranks
  after the others (25 Nov; silver has no such rule).
- sister lines (several open lines of one item at one supplier): the quantity, then the email's
  old date against each line's original date OR the last promise an earlier email gave for it
  (`promises`), then the original date and the order number rank them; when the best two still
  tie on all of these, a high pick is medium (`sister_lines`, 25 Nov). Nothing after the
  email is read.
- pushed sister first (`sister_pushed`, 27 Nov): after the quantity match, a line whose current
  promise (the last promise an earlier email gave, else its original date) is before the
  email's new date ranks first: that is the line the announcement pushes out. Stale residual
  lines are never preferred this way, and a new date on or before the email's old date (a
  pull-in) pushes nothing.
- order-level events (step 3) are built by the delay-event builder (S6), not here.

Strict replay: silver learns the supplier-code map from all readings (hindsight); here a
reading only uses codes learned from readings sent before it.
"""

from bisect import bisect_left, insort
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb

from steps.shared.contract import schema as cs
from steps.shared.nightly.config import LinkingConfig

LEVEL_ORDER_RULE, LEVEL_ORDER, LEVEL_LINK, LEVEL_SUPPLIER, LEVEL_MAIN, LEVEL_ANY = 1, 2, 3, 4, 5, 6
AFTER_EMAIL_PENALTY = 10

# Float equality on quantities, not a business tolerance.
_QTY_EPS = 0.01
# A quantity this many times the PO's is a thousands separator read as a decimal ("1.000" → 1000):
# it is divided back by `_THOUSANDS`. A format fix, not a tolerance, so it is not config.
_FORMAT_FACTOR, _THOUSANDS = 100, 1000

# Silver's confidence table: these levels are high (medium when the PO was entered after the
# email); the next ones are medium; every other level is low. One change from silver: a rule link
# alone is medium. On the live replay of 18 Nov it was the only high level under 95% agreement
# with silver (32 of 36), and the receipts could not tell the two picks apart (decisions 19 Nov).
_HIGH_LEVELS = frozenset(
    {
        "llm_order+rule_link",
        "llm_order",
        "thread_link",
        "supplier_item_qty",
        "supplier_item_unique",
    }
)
_MEDIUM_LEVELS = frozenset(
    {"rule_link", "supplier_item_multi", "item_main_supplier_unique", "item_any_supplier_unique"}
)

OrderKey = tuple[str, str, str]  # (a, s, n)
LineKey = tuple[str, str, str, str]  # (a, s, n, r)


@dataclass(frozen=True)
class PoLine:
    a: str
    s: str
    n: str
    r: str
    supplier: str
    item: str
    qty: float | None
    d_order: date | None
    d_original: date | None
    d_received: date | None
    # final value: read only by the rule links' `silver` mode, to reproduce silver's window
    d_due: date | None = None


@dataclass(frozen=True)
class Candidate:
    rank: int
    po: PoLine
    level: int
    match_level: str
    match_confidence: str
    n_at_level: int
    llm_order_hit: bool
    main_supplier: bool
    qty_hit: bool
    po_after_email: bool
    same_supplier: bool = False
    rule_link_hit: bool = False
    thread_link_hit: bool = False
    # the next candidate is a line of the same item at the same supplier that nothing known at
    # the email date tells apart (confidence capped at medium)
    sister_tie: bool = False


class SupplierCodeMap:
    """(supplier account, the supplier's own item code) → our item, learned from readings.

    Silver's supplier-code dictionary: a reading that gives both a catalogue item and the
    supplier's code teaches the pair. The caller feeds only readings whose item is a catalogue
    code, with the sender's accounts (none for a forwarder, which writes other suppliers' codes).
    A lookup sees only readings sent strictly before its date (replay rule; the same day is
    excluded, as the sender map), and answers only when the code maps to exactly one item."""

    def __init__(self) -> None:
        # (account, code) -> sorted (sent, item); a list, not a set, so a lookup can cut by date
        self._seen: dict[tuple[str, str], list[tuple[date, str]]] = {}

    def learn(self, sent: date, account: str, supplier_code: str | None, item: str | None) -> None:
        code, ours = _code(supplier_code), _code(item)
        if not account or not code or not ours:
            return
        insort(self._seen.setdefault((account, code), []), (sent, ours))

    def lookup(self, account: str, code: str | None, before: date) -> str | None:
        key = _code(code)
        entries = self._seen.get((account, key)) if key else None
        if not entries:
            return None
        # every entry sent before `before`: items are non-empty, so they sort after ""
        items = {item for _, item in entries[: bisect_left(entries, (before, ""))]}
        return next(iter(items)) if len(items) == 1 else None


def _code(value: str | None) -> str:
    return (value or "").strip().upper()


class PackageIndex:
    """`po_lines` by item and by order (`(a, n)`, all series), plus the item catalogue, read
    once from the package, and the linking config its windows come from. A line whose `n` is
    not a number cannot be quoted, so it is in no order."""

    def __init__(
        self,
        po_lines: Iterable[PoLine],
        catalogue: dict[str, tuple[str, str]],
        cfg: LinkingConfig | None = None,
    ) -> None:
        self.by_item: dict[str, list[PoLine]] = {}
        self.by_order: dict[tuple[str, int], list[PoLine]] = {}
        for line in po_lines:
            self.by_item.setdefault(line.item, []).append(line)
            if line.n.strip().isdigit():
                self.by_order.setdefault((line.a.strip(), int(line.n)), []).append(line)
        self.catalogue = catalogue  # item → (main supplier, second supplier)
        self.cfg = cfg or LinkingConfig()
        # the order years the package holds (rule links' `YY/N`): once here, not per email
        self.years = frozenset(int(a) for a, _ in self.by_order if a.isdigit())
        # fix_item's catalogue scan per unknown code; the index is never changed after build
        self._catalogue_fixes: dict[str, tuple[str, str | None]] = {}

    @classmethod
    def empty(cls, cfg: LinkingConfig | None = None) -> "PackageIndex":
        return cls((), {}, cfg)

    @classmethod
    def load(cls, data_dir: Path, cfg: LinkingConfig | None = None) -> "PackageIndex":
        root = data_dir / cs.CONTRACT_DIR
        with duckdb.connect() as con:
            rows = con.execute(
                "SELECT a, s, n, r, upper(trim(supplier)), upper(trim(item)), qty, d_order, "
                "d_original, d_received, d_due FROM read_parquet(?)",
                [str(root / cs.PO_LINES.file)],
            ).fetchall()
            items = con.execute(
                "SELECT upper(trim(ar_codart)), upper(trim(coalesce(ar_forn, ''))), "
                "upper(trim(coalesce(ar_forn2, ''))) FROM read_parquet(?)",
                [str(root / cs.ITEM_MASTER.file)],
            ).fetchall()
        return cls((PoLine(*row) for row in rows), {i: (f1, f2) for i, f1, f2 in items}, cfg)

    def fix_item(
        self,
        item: str | None,
        *,
        supplier_code: str | None = None,
        accounts: frozenset[str] = frozenset(),
        sent: date | None = None,
        codes: SupplierCodeMap | None = None,
    ) -> tuple[str | None, str | None]:
        """(item, how): unchanged when known; else, in silver's order, the one item the sender's
        supplier code map gives for the code or the line's supplier code, the longest catalogue
        prefix of the code, or the only catalogue code that extends it."""
        if item is None or item in self.catalogue or not self.catalogue:
            return item, None
        if codes is not None and sent is not None:
            mapped = {
                found
                for account in accounts
                for code in (item, supplier_code)
                if (found := codes.lookup(account, code, sent)) in self.catalogue
            }
            # two codes or two accounts pointing to different items: no evidence, no fix
            if len(mapped) == 1:
                return mapped.pop(), "supplier_code_map"
        fixed = self._catalogue_fixes.get(item)
        if fixed is None:
            fixed = self._catalogue_fixes[item] = self._catalogue_fix(item)
        return fixed

    def _catalogue_fix(self, item: str) -> tuple[str, str | None]:
        """The two scans of the whole catalogue; depend on the code only, so memoised."""
        prefixes = [c for c in self.catalogue if len(c) >= 7 and item.startswith(c)]
        if prefixes:
            return max(prefixes, key=len), "catalogue_prefix"
        if len(item) >= 7:
            extensions = [c for c in self.catalogue if c.startswith(item)]
            if len(extensions) == 1:
                return extensions[0], "unique_extension"
        return item, None

    def no_match_reason(self, item: str | None, *, sent: date | None = None) -> str:
        """Why an item has no candidate. With `sent`: `none:already_received` when one of the
        item's PO lines was received in the `already_received_lookback_days` before the email
        (silver's rule; only called when no line of the item is open at the email date)."""
        if item is None:
            return "none:no_item"
        if self.catalogue and item not in self.catalogue:
            return "none:item_not_in_catalogue"
        if item not in self.by_item:
            return "none:item_never_on_a_po"
        if sent is not None:
            since = sent - timedelta(days=self.cfg.already_received_lookback_days)
            if any(
                p.d_received is not None and since <= p.d_received < sent
                for p in self.by_item[item]
            ):
                return "none:already_received"
        return "none:no_open_po_line_at_email_date"

    def order_item_total(self, po: PoLine) -> float:
        return sum(
            p.qty or 0.0
            for p in self.by_item.get(po.item, ())
            if (p.a, p.s, p.n) == (po.a, po.s, po.n)
        )

    def open_total(self, po: PoLine, sent: date) -> float:
        """The item's quantity on the PO supplier's lines ordered by `sent` and still open then
        (silver's `open_total`). Silver compares the last 4 digits of the account (its tag);
        the app has the account, so it compares the whole account."""
        return sum(
            p.qty or 0.0
            for p in self.by_item.get(po.item, ())
            if p.supplier == po.supplier
            and p.d_order is not None
            and p.d_order <= sent
            and (p.d_received is None or p.d_received >= sent)
        )


def _level(order: bool, rule: bool, thread: bool, same: bool, qty: bool, main: bool) -> int:
    if order:
        return LEVEL_ORDER_RULE if rule else LEVEL_ORDER
    if rule or thread or (same and qty):
        return LEVEL_LINK
    if same:
        return LEVEL_SUPPLIER
    return LEVEL_MAIN if main else LEVEL_ANY


def _level_name(level: int, n_at_level: int, *, rule: bool = False, thread: bool = False) -> str:
    base = level % AFTER_EMAIL_PENALTY
    if base == LEVEL_ORDER_RULE:
        return "llm_order+rule_link"
    if base == LEVEL_ORDER:
        return "llm_order"
    if base == LEVEL_LINK:
        return "rule_link" if rule else ("thread_link" if thread else "supplier_item_qty")
    kind = {LEVEL_SUPPLIER: "supplier_item", LEVEL_MAIN: "item_main_supplier"}.get(
        base, "item_any_supplier"
    )
    return f"{kind}_{'unique' if n_at_level == 1 else 'multi'}"


def _confidence(match_level: str, po_after_email: bool) -> str:
    if match_level in _HIGH_LEVELS:
        return "medium" if po_after_email else "high"
    if match_level in _MEDIUM_LEVELS:
        return "medium"
    return "low"


def _qty_hit(quantity: float | None, po_qty: float | None) -> bool:
    if quantity is None or po_qty is None:
        return False
    return abs(po_qty - quantity) < _QTY_EPS or abs(po_qty - quantity / _THOUSANDS) < _QTY_EPS


def candidates(
    index: PackageIndex,
    *,
    item: str | None,
    order_n: int | None,
    order_years: str | None,
    quantity: float | None,
    old_date: date | None,
    sent: date,
    sender_accounts: frozenset[str] = frozenset(),
    rule_keys: frozenset[OrderKey] = frozenset(),
    thread_keys: frozenset[OrderKey] = frozenset(),
    promises: Mapping[LineKey, date] | None = None,
    new_date: date | None = None,
) -> list[Candidate]:
    """Every candidate PO line, best first (rank 1 = silver's pick).

    `sender_accounts`: the sender's supplier accounts (empty: unknown or forwarder).
    `rule_keys`: the `(a, s, n)` orders of this email's rule links. `thread_keys`: orders linked
    by earlier emails of the thread (the caller keeps them to emails before this one).
    `promises`: the last new date an earlier email gave per PO line (the caller keeps them to
    emails before this one). `new_date`: the line's announced new date (`sister_pushed`)."""
    if item is None:
        return []
    years = set((order_years or "").split(","))
    main = index.catalogue.get(item, ("", ""))
    window_end = sent + timedelta(days=index.cfg.candidate_window_days)
    stale_days = index.cfg.stale_line_days
    stale_before = sent - timedelta(days=stale_days)
    # a new date before the email's old date pulls a line in: no line is pushed out
    if new_date is not None and old_date is not None and new_date <= old_date:
        new_date = None
    scored = []
    for po in index.by_item.get(item, ()):
        if po.d_order is None or po.d_order > window_end:
            continue
        if po.d_received is not None and po.d_received < sent:
            continue
        order_hit = order_n is not None and po.n.strip().isdigit() and int(po.n) == order_n
        order_hit = order_hit and po.a.strip() in years
        key3 = (po.a, po.s, po.n)
        rule_hit, thread_hit = key3 in rule_keys, key3 in thread_keys
        after = po.d_order > sent
        is_main = po.supplier in main and po.supplier != ""
        same = po.supplier in sender_accounts
        qty_hit = _qty_hit(quantity, po.qty)
        level = _level(order_hit, rule_hit, thread_hit, same, qty_hit, is_main)
        level += AFTER_EMAIL_PENALTY if after and not order_hit else 0
        gap = _old_date_gap(old_date, po, promises if index.cfg.sister_lines else None)
        stale = bool(stale_days) and po.d_original is not None and po.d_original < stale_before
        pushed = index.cfg.sister_pushed and not stale and _pushed(po, new_date, promises)
        key = (
            level,
            not qty_hit,
            not pushed,
            not is_main,
            stale,
            gap,
            po.d_original or date.max,
            po.a,
            po.n,
            po.r,
        )
        flags = (order_hit, is_main, qty_hit, after, same, rule_hit, thread_hit)
        scored.append((key, po, level, flags))
    scored.sort(key=lambda t: t[0])
    # key[:6] = level, quantity, pushed, main supplier, stale, old-date gap: what the email can
    # tell
    tie = (
        index.cfg.sister_lines
        and len(scored) > 1
        and scored[0][1].supplier == scored[1][1].supplier
        and scored[0][0][:6] == scored[1][0][:6]
    )
    per_level: dict[int, int] = {}
    for entry in scored:
        per_level[entry[2]] = per_level.get(entry[2], 0) + 1
    out = []
    for rank, (_, po, level, flags) in enumerate(scored, 1):
        order_hit, is_main, qty_hit, after, same, rule_hit, thread_hit = flags
        name = _level_name(level, per_level[level], rule=rule_hit, thread=thread_hit)
        confidence = _confidence(name, after)
        sister = tie and rank == 1
        if sister and confidence == "high":
            confidence = "medium"
        out.append(
            Candidate(
                rank=rank,
                po=po,
                level=level,
                match_level=name,
                match_confidence=confidence,
                n_at_level=per_level[level],
                llm_order_hit=order_hit,
                main_supplier=is_main,
                qty_hit=qty_hit,
                po_after_email=after,
                same_supplier=same,
                rule_link_hit=rule_hit,
                thread_link_hit=thread_hit,
                sister_tie=sister,
            )
        )
    return out


def _pushed(po: PoLine, new_date: date | None, promises: Mapping[LineKey, date] | None) -> bool:
    """The announcement moves this line out: its current promise (the last one an earlier email
    gave, else the original date) is before the new date."""
    if new_date is None:
        return False
    current = (promises or {}).get((po.a, po.s, po.n, po.r)) or po.d_original
    return current is not None and current < new_date


def _old_date_gap(
    old_date: date | None, po: PoLine, promises: Mapping[LineKey, date] | None
) -> int:
    """Days between the email's old date and the line's original date or, when closer, the
    last promise an earlier email gave for the line; 0 without an old date."""
    if old_date is None:
        return 0
    known = [po.d_original] if po.d_original else []
    promised = promises.get((po.a, po.s, po.n, po.r)) if promises else None
    if promised is not None:
        known.append(promised)
    return min((abs((old_date - d).days) for d in known), default=0)


def qty_scope(
    index: PackageIndex,
    quantity: float | None,
    qty_status: str,
    pick: Candidate | None,
    *,
    sent: date | None = None,
) -> tuple[str, float | None]:
    """(qty_scope, qty_used) as silver's `qs` step. `open_total` (the quantity is the item's
    open total at the PO supplier) needs the email's `sent` date."""
    po_qty = pick.po.qty if pick else None
    if quantity is None or po_qty is None or pick is None:
        return "none", po_qty
    if qty_status == "not_in_text":
        return "not_in_text", po_qty
    if quantity <= po_qty * (1 + index.cfg.qty_over_tolerance):
        return "line", quantity
    if quantity >= po_qty * _FORMAT_FACTOR:
        return "number_format_fix", min(quantity / _THOUSANDS, po_qty)
    if abs(quantity - index.order_item_total(pick.po)) < _QTY_EPS:
        return "po_item_total", po_qty
    if sent is not None and abs(quantity - index.open_total(pick.po, sent)) < _QTY_EPS:
        return "open_total", po_qty
    return "mismatch", po_qty
