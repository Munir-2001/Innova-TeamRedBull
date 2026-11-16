# Step 3 · PO line: finds and ranks the PO lines an extracted email line may be about.
# Input -> output: cleaned line + package po_lines -> ranked candidates, quantity scope.
# Called by: s02_delay_event/extract.py.
"""Link candidates: the PO lines one extracted line may talk about, from the contract package.

Port of silver's `build_delay_events.py` steps 1–2 and the quantity scope, limited to what the
package holds (`docs/reference/nightly.md`, gaps):
- item fix: `catalogue_prefix` and `unique_extension` against `item_master` (the supplier-code
  map needs the sender's supplier tag, which the nightly does not have yet);
- candidates: same item, ordered on or before email + 30 d, not fully received before the email;
- levels: `llm_order` (order number and year match), `item_main_supplier_*` (the PO supplier is
  the item's main supplier), `item_any_supplier_*`; a PO entered after the email ranks last unless
  the order number matches. Rule links, thread links and the sender's supplier tag are not used;
- order-level events (step 3) are not built.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb

from steps.shared.contract import schema as cs

LEVEL_ORDER, LEVEL_MAIN, LEVEL_ANY = 2, 5, 6
AFTER_EMAIL_PENALTY = 10
CANDIDATE_WINDOW_DAYS = 30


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


class PackageIndex:
    """`po_lines` by item and by order (`(a, n)`, all series), plus the item catalogue, read
    once from the package. A line whose `n` is not a number cannot be quoted, so it is in no
    order."""

    def __init__(self, po_lines: Iterable[PoLine], catalogue: dict[str, tuple[str, str]]) -> None:
        self.by_item: dict[str, list[PoLine]] = {}
        self.by_order: dict[tuple[str, int], list[PoLine]] = {}
        for line in po_lines:
            self.by_item.setdefault(line.item, []).append(line)
            if line.n.strip().isdigit():
                self.by_order.setdefault((line.a.strip(), int(line.n)), []).append(line)
        self.catalogue = catalogue  # item → (main supplier, second supplier)

    @classmethod
    def empty(cls) -> "PackageIndex":
        return cls((), {})

    @classmethod
    def load(cls, data_dir: Path) -> "PackageIndex":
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
        return cls((PoLine(*row) for row in rows), {i: (f1, f2) for i, f1, f2 in items})

    def fix_item(self, item: str | None) -> tuple[str | None, str | None]:
        """(item, how): unchanged when known; else the longest catalogue prefix of the code, or
        the only catalogue code that extends it (silver's fixes 2 and 3)."""
        if item is None or item in self.catalogue or not self.catalogue:
            return item, None
        prefixes = [c for c in self.catalogue if len(c) >= 7 and item.startswith(c)]
        if prefixes:
            return max(prefixes, key=len), "catalogue_prefix"
        if len(item) >= 7:
            extensions = [c for c in self.catalogue if c.startswith(item)]
            if len(extensions) == 1:
                return extensions[0], "unique_extension"
        return item, None

    def no_match_reason(self, item: str | None) -> str:
        if item is None:
            return "none:no_item"
        if self.catalogue and item not in self.catalogue:
            return "none:item_not_in_catalogue"
        if item not in self.by_item:
            return "none:item_never_on_a_po"
        return "none:no_open_po_line_at_email_date"

    def order_item_total(self, po: PoLine) -> float:
        return sum(
            p.qty or 0.0
            for p in self.by_item.get(po.item, ())
            if (p.a, p.s, p.n) == (po.a, po.s, po.n)
        )


def _level_name(level: int, n_at_level: int) -> str:
    base = level % AFTER_EMAIL_PENALTY
    if base == LEVEL_ORDER:
        return "llm_order"
    kind = "item_main_supplier" if base == LEVEL_MAIN else "item_any_supplier"
    return f"{kind}_{'unique' if n_at_level == 1 else 'multi'}"


def _confidence(match_level: str, po_after_email: bool) -> str:
    if match_level == "llm_order":
        return "medium" if po_after_email else "high"
    if match_level in ("item_main_supplier_unique", "item_any_supplier_unique"):
        return "medium"
    return "low"


def _qty_hit(quantity: float | None, po_qty: float | None) -> bool:
    if quantity is None or po_qty is None:
        return False
    return abs(po_qty - quantity) < 0.01 or abs(po_qty - quantity / 1000) < 0.01


def candidates(
    index: PackageIndex,
    *,
    item: str | None,
    order_n: int | None,
    order_years: str | None,
    quantity: float | None,
    old_date: date | None,
    sent: date,
) -> list[Candidate]:
    """Every candidate PO line, best first (rank 1 = silver's pick)."""
    if item is None:
        return []
    years = set((order_years or "").split(","))
    main = index.catalogue.get(item, ("", ""))
    scored = []
    for po in index.by_item.get(item, ()):
        if po.d_order is None or po.d_order > sent + timedelta(days=CANDIDATE_WINDOW_DAYS):
            continue
        if po.d_received is not None and po.d_received < sent:
            continue
        order_hit = order_n is not None and po.n.strip().isdigit() and int(po.n) == order_n
        order_hit = order_hit and po.a.strip() in years
        after = po.d_order > sent
        is_main = po.supplier in main and po.supplier != ""
        level = LEVEL_ORDER if order_hit else (LEVEL_MAIN if is_main else LEVEL_ANY)
        level += AFTER_EMAIL_PENALTY if after and not order_hit else 0
        qty_hit = _qty_hit(quantity, po.qty)
        gap = abs((old_date - po.d_original).days) if old_date and po.d_original else 0
        key = (level, not qty_hit, not is_main, gap, po.d_original or date.max, po.a, po.n, po.r)
        scored.append((key, po, level, order_hit, is_main, qty_hit, after))
    scored.sort(key=lambda t: t[0])
    per_level: dict[int, int] = {}
    for entry in scored:
        per_level[entry[2]] = per_level.get(entry[2], 0) + 1
    out = []
    for rank, (_, po, level, order_hit, is_main, qty_hit, after) in enumerate(scored, 1):
        name = _level_name(level, per_level[level])
        out.append(
            Candidate(
                rank=rank,
                po=po,
                level=level,
                match_level=name,
                match_confidence=_confidence(name, after),
                n_at_level=per_level[level],
                llm_order_hit=order_hit,
                main_supplier=is_main,
                qty_hit=qty_hit,
                po_after_email=after,
            )
        )
    return out


def qty_scope(
    index: PackageIndex, quantity: float | None, qty_status: str, pick: Candidate | None
) -> tuple[str, float | None]:
    """(qty_scope, qty_used) as silver's `qs` step; `open_total` needs the supplier tag."""
    po_qty = pick.po.qty if pick else None
    if quantity is None or po_qty is None or pick is None:
        return "none", po_qty
    if qty_status == "not_in_text":
        return "not_in_text", po_qty
    if quantity <= po_qty * 1.05:
        return "line", quantity
    if quantity >= po_qty * 100:
        return "number_format_fix", min(quantity / 1000, po_qty)
    if abs(quantity - index.order_item_total(pick.po)) < 0.01:
        return "po_item_total", po_qty
    return "mismatch", po_qty
