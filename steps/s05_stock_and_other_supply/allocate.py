# Step 5 · Stock and other supply: gives supply to demands in need-date order; a demand is covered
#   when cumulative supply reaches cumulative demand.
# Input -> output: demands (need date, qty) + arrivals (date, qty) -> cover date per demand.
# Called by: s05_stock_and_other_supply/shortage.py (_level1).
"""Supply-to-demand allocation, ported as is from `build_impact_v0.py::allocate`.

Earliest need served first; a demand is covered on the date cumulative supply reaches cumulative
demand. Stock is not a term here: the caller passes only supply arrivals (stock unknown = 0).
"""

from collections.abc import Hashable, Sequence
from datetime import date

QTY_TOLERANCE = 1e-9  # reference: `cum_s + 1e-9` on both comparisons


def allocate[K: Hashable](
    demands: Sequence[tuple[K, date, float | None]],
    supplies: Sequence[tuple[date, float]],
) -> dict[K, date | None]:
    """`demands`: (key, need_date, qty) already sorted by need date; `supplies`: (arrival, qty).

    Returns {key: cover date or None}. The cover date is the arrival of the supply that made
    cumulative supply reach cumulative demand, or None when all supply is not enough.
    """
    sup = sorted(supplies)
    cum_d, cum_s, j = 0.0, 0.0, 0
    out: dict[K, date | None] = {}
    for key, need, qty in demands:
        cum_d += max(qty or 0.0, 0.0)
        while j < len(sup) and cum_s + QTY_TOLERANCE < cum_d:
            cum_s += sup[j][1]
            j += 1
        out[key] = sup[j - 1][0] if (cum_s + QTY_TOLERANCE >= cum_d and j > 0) else None
        if cum_d <= 0:
            # reference: a demand with no cumulative demand yet is covered on its own need date
            out[key] = need
    return out
