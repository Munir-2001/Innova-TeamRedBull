# Step 9 · Proposal: "accept until X": the latest arrival of the delayed quantity that still hits no
#   need on or after as_of (post-parity, planner cases 25 Nov 2026).
# Input -> output: the judged level-1 rows (cover_base) + the supply -> one date or None.
# Called by: steps/pipeline/impact_event.py.
"""The cover-safe date of a delay event (`impact_events.accept_until`, our estimate).

The delayed quantity (its later part on a split) is moved to a trial arrival X, everything else
stays: the other supply, the stock, the part of a split that comes first. X hits when some
level-1 / BOM demand needed on or after as_of gets extra days short against the baseline, the
same rule as `delay_days` (`s05.shortage`). Demands needed before as_of never decide X: no
arrival from as_of on can serve them in time.

Arriving later never serves a demand earlier, so "X hits" is monotone in X. A demand gets extra
days short once X passes the later of its need date and its baseline cover (a common part may be
short in the baseline too: only the extra counts), so "X hits" only switches on the day after one
of those dates. The answer is therefore one of them, found by binary search. None: no demand,
nothing moves, or no arrival in the horizon hits one. The
proposal values are unchanged: the UI shows "accept until X" next to `accept`.
"""

from datetime import date, timedelta

from steps.s04_new_date.arrival import Arrival, Row
from steps.s05_stock_and_other_supply.allocate import allocate
from steps.s05_stock_and_other_supply.shortage import _short_days, demand_order

DAY = timedelta(days=1)


# Step 9 · Proposal:
def accept_until(
    d1: list[Row],
    fixed: list[Arrival],
    delayed: list[Arrival],
    as_of: date,
    horizon_end: date,
) -> date | None:
    """See the module doc. `d1` = the judged level-1 rows with `cover_base` (as `_level1` leaves
    them, the baseline already in); `fixed` = stock + other supply; `delayed` = the delayed line's
    arrivals with the delay (`delayed[:-1]` is kept: the last part is the one that moves)."""
    if not delayed or delayed[-1][1] <= 0:
        return None
    rows = sorted(enumerate(d1), key=lambda kr: (*demand_order(kr[1]), kr[0]))
    demands = [(k, r["need_date"], float(r["qty_needed"] or 0)) for k, r in rows]
    future = [(k, r) for k, r in rows if r["need_date"] >= as_of]
    if not future:
        return None
    keep, qty = delayed[:-1], delayed[-1][1]

    def hits(arrival: date) -> bool:
        cover = allocate(demands, [*fixed, *keep, (arrival, qty)])
        return any(
            _short_days(cover[k], r["need_date"], horizon_end)
            > _short_days(r["cover_base"], r["need_date"], horizon_end)
            for k, r in future
        )

    needs: list[date] = sorted(
        {max(r["need_date"], r["cover_base"] or r["need_date"]) for _, r in future}
    )
    if hits(needs[0]):
        return None
    if not hits(needs[-1] + DAY):
        return None
    lo, hi = 0, len(needs) - 1  # the first date whose next day hits
    while lo < hi:
        mid = (lo + hi) // 2
        if hits(needs[mid] + DAY):
            hi = mid
        else:
            lo = mid + 1
    return needs[lo]
