# Step 5 · Stock and other supply: the level-1 / BOM demands get the supply with the delay and
#   without it (the baseline); only the extra days short count.
# Input -> output: the event's links + the two arrival lists -> level-1 rows with cover_new,
#   cover_base and delay_days.
# Called by: steps/pipeline/impact_event.py.
"""Level 1 of the per-event impact, ported as is from the event loop of
`build_impact_v0.py::main`. Stock is unknown = 0: only supply arrivals count.

The new completion of each level-1 order (step 6) is set by the pipeline right after this step
(`s06_production_orders.production.set_new_completions`), on the same rows."""

from datetime import date
from typing import Any

from steps.s04_new_date.arrival import Arrival, Row
from steps.s05_stock_and_other_supply.allocate import allocate

DEMAND_ORDER = ("need_date", "level", "pa", "ps", "pn", "pr", "ca", "cn", "cr")
"""Allocation order of the level-1 / BOM demands (2 Nov, agreed with silver for parity: the
reference re-runs with the same rule). Nulls sort last. Supplies are ordered by (date, qty)."""


# Step 5 · Stock and other supply:
def demand_order(row: Row) -> tuple[tuple[bool, Any], ...]:
    return tuple((row[c] is None, row[c]) for c in DEMAND_ORDER)


# Step 5 · Stock and other supply:
def is_level1(row: Row) -> bool:
    """A demand the allocation serves: a level-1 production order or a BOM demand."""
    return bool(row["level"] == 1 or row["demand_source"] == "bom")


# Step 5 · Stock and other supply:
def _level1(
    links: list[Row], new: list[Arrival], base: list[Arrival], horizon_end: date
) -> list[Row]:
    d1 = [dict(r) for r in links if is_level1(r) and r["need_date"] is not None]
    demands = sorted(
        ((k, r["need_date"], float(r["qty_needed"] or 0)) for k, r in enumerate(d1)),
        key=lambda x: (*demand_order(d1[x[0]]), x[0]),
    )
    cov_new, cov_base = allocate(demands, new), allocate(demands, base)
    for k, r in enumerate(d1):
        r["cover_new"], r["cover_base"] = cov_new[k], cov_base[k]
        short_new = _short_days(r["cover_new"], r["need_date"], horizon_end)
        short_base = _short_days(r["cover_base"], r["need_date"], horizon_end)
        r["delay_days"] = max(short_new - short_base, 0)
    return d1


# Step 5 · Stock and other supply:
def _short_days(cover: date | None, need: date, horizon_end: date) -> int:
    return max(((cover if cover is not None else horizon_end) - need).days, 0)
