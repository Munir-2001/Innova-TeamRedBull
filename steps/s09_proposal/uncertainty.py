# Step 9 · Proposal: the uncertainty flags of one event: what the answer rests on that may be
#   wrong (a need date we cannot pin, a re-planned order, the stock estimate, a loose link).
# Input -> output: the event row, its judged level-1 rows, the new arrival and the hit counts
#   with and without the stock -> the flag codes.
# Called by: steps/pipeline/impact_event.py.
"""Uncertainty flags (29 Nov 2026, the owner's rule: an uncertain date is better than a wrong
date). Deterministic and as_of-safe: every input is something the engine already read as of the
email day. The flags never change the allocation, the hit or the proposal; they say when the
answer should not be trusted blindly. An `accept` with a flag is shown "no impact found -
check" (API and UI); no `accept` is ever shown as an accepted delay (decisions.md, 29 Nov 2026).

Flags, in this order (`UNCERTAINTY_FLAGS`):
- `need_date_uncertain`: a level-1 demand belongs to a production order with several lines whose
  line dates fall on both sides of the new arrival (need by the earliest line before it, by the
  latest line on or after it). The components join on the order header, so their line, hence
  their need date, is unknown.
- `mrp_moved`: a level-1 demand's order has a Cyberplan move message known by the email day
  (`mrp_moves`) whose implied need date falls on the other side of the new arrival from ours: the
  order is being re-planned. Cyberplan's date is shown, never used as ours.
- `stock_decisive`: the stock on hand (our reconstructed estimate) is what covers the demand:
  without it the delay would hit more level-1 demands.
- `supply_uncertain`: other open PO lines of the item from the delayed line's supplier are due
  before the new arrival, and whether they come on their date or with the late line changes the
  demands hit (on the live data most of them arrive with the late one).
- `link_uncertain`: the email -> PO link is order-level or of medium confidence.
"""

from datetime import date

from steps.s04_new_date.arrival import Row

NEED_DATE_UNCERTAIN = "need_date_uncertain"
MRP_MOVED = "mrp_moved"
STOCK_DECISIVE = "stock_decisive"
SUPPLY_UNCERTAIN = "supply_uncertain"
LINK_UNCERTAIN = "link_uncertain"
UNCERTAINTY_FLAGS = (
    NEED_DATE_UNCERTAIN,
    MRP_MOVED,
    STOCK_DECISIVE,
    SUPPLY_UNCERTAIN,
    LINK_UNCERTAIN,
)


# Step 9 · Proposal:
def link_uncertain(event: Row) -> bool:
    return event.get("event_scope") == "order" or event.get("match_confidence") == "medium"


def _sides_differ(one: date | None, other: date | None, new_arr: date) -> bool:
    """True when one date is before the new arrival and the other on or after it."""
    if one is None or other is None:
        return False
    return (one < new_arr) != (other < new_arr)


# Step 9 · Proposal:
def need_date_uncertain(row: Row, new_arr: date) -> bool:
    return _sides_differ(row.get("need_date_earliest"), row.get("need_date_latest"), new_arr)


# Step 9 · Proposal:
def mrp_moved(row: Row, new_arr: date) -> bool:
    return _sides_differ(row.get("mrp_need_date"), row.get("need_date"), new_arr)


# Step 9 · Proposal:
def uncertainty_flags(
    event: Row,
    d1: list[Row],
    new_arr: date,
    hit: int,
    hit_without_stock: int | None,
    hit_siblings_other_way: int | None = None,
) -> tuple[str, ...]:
    """The event's flags. `d1` = its judged level-1 rows, `hit` = the level-1 demands hit,
    `hit_without_stock` = the same with no stock on hand (None when no stock was used),
    `hit_siblings_other_way` = the same with the supplier's other lines due before the new
    arrival treated the other way (None when there are none)."""
    flags = set()
    if any(need_date_uncertain(r, new_arr) for r in d1):
        flags.add(NEED_DATE_UNCERTAIN)
    if any(mrp_moved(r, new_arr) for r in d1):
        flags.add(MRP_MOVED)
    if hit_without_stock is not None and hit_without_stock > hit:
        flags.add(STOCK_DECISIVE)
    if hit_siblings_other_way is not None and hit_siblings_other_way != hit:
        flags.add(SUPPLY_UNCERTAIN)
    if link_uncertain(event):
        flags.add(LINK_UNCERTAIN)
    return tuple(f for f in UNCERTAINTY_FLAGS if f in flags)


# Step 9 · Proposal:
def flags_text(flags: tuple[str, ...]) -> str | None:
    """The `impact_events.uncertainty` value: comma-separated, null when none."""
    return ",".join(flags) if flags else None


# Step 9 · Proposal:
def parse_flags(text: str | None) -> tuple[str, ...]:
    return tuple(f for f in (text or "").split(",") if f)
