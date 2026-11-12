# Step 6 · Production orders: new completion of each hit production order, and the levels above
#   (a parent is late by the child's overshoot of its need date, minus the baseline).
# Input -> output: level-1 rows with delay_days -> new_completion; the event's links -> the rows
#   of levels 2..max with their delay_days and new_completion.
# Called by: steps/pipeline/impact_event.py.
"""Levels 1..max of the per-event impact, ported as is from the event loop of
`build_impact_v0.py::main`."""

from collections import defaultdict
from datetime import date, timedelta

from steps.s04_new_date.arrival import Row


# Step 6 · Production orders:
def set_new_completions(d1: list[Row]) -> list[Row]:
    """Level 1: new completion = planned completion + delay_days, on each row (in place)."""
    for r in d1:
        r["new_completion"] = _new_completion(r)
    return d1


# Step 6 · Production orders:
def _new_completion(row: Row) -> date | None:
    plan_end = row["d_plan_end"]
    return plan_end + timedelta(days=int(row["delay_days"])) if plan_end is not None else None


# ---- levels 2..max: a parent is late by the child's overshoot minus the baseline -------------


# Step 6 · Production orders:
def _propagate(links: list[Row], d1: list[Row]) -> list[Row]:
    out: list[Row] = []
    prev = d1
    max_level = max((r["level"] for r in links), default=1)
    for level in range(2, max_level + 1):
        cur = [dict(r) for r in links if r["level"] == level and r["demand_source"] == "as_built"]
        if not cur:
            break
        late_by_item: dict[str, list[tuple[date, date]]] = defaultdict(list)
        for p in prev:
            if p["prod_item"] is not None and p["new_completion"] is not None:
                late_by_item[p["prod_item"]].append((p["new_completion"], p["d_plan_end"]))
        for r in cur:
            r["delay_days"] = _parent_extra(late_by_item.get(r["need_item"], []), r["need_date"])
            r["cover_new"], r["cover_base"] = None, None
            r["new_completion"] = _new_completion(r)
        out.extend(cur)
        prev = cur
    return out


# Step 6 · Production orders:
def _parent_extra(children: list[tuple[date, date]], need: date | None) -> int:
    best = 0
    if need is None:
        return best
    for new_completion, plan_end in children:
        extra = max((new_completion - need).days, 0) - max((plan_end - need).days, 0)
        best = max(best, extra)
    return best
