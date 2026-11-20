# Pipeline (steps 4-9): the per-event impact: arrival (step 4), allocation with and without the
#   delay (step 5), new completions up the BOM (step 6), customer slack (step 7), proposal and
#   priority (step 9).
# Input -> output: event + supply_demand_links + other supply -> impact_links rows + one
#   impact_events row.
# Called by: shared/engine/run.py, the impact tool.
"""Per-event impact, ported as is from the event loop of `build_impact_v0.py::main`.

Rows are plain dicts keyed by the column names in `schema.py` (links in, impact rows out),
dates are `datetime.date`, missing = None. Stock is unknown = 0: only supply arrivals count.

Post-parity (stock, #1): with `cfg.stock_mode = on` and a known reading, the usable stock is one
more arrival on the as_of day, in the run with the delay AND in the baseline. So stock never
creates delay days by itself: it only changes which demands wait for the delayed line.
"""

from datetime import timedelta
from typing import Any

from steps.s04_new_date.arrival import (
    Arrival,
    Reslip,
    Row,
    arrival_date,
    delayed_arrivals,
    event_qty,
)
from steps.s05_stock_and_other_supply.shortage import _level1
from steps.s05_stock_and_other_supply.stock import StockReading
from steps.s06_production_orders.production import _propagate, set_new_completions
from steps.s07_customer_orders.margin import (
    NO_TERMS,
    MarginTerms,
    _customer_slack,
    apply_t2,
    delay_working_days,
    slack_working_days,
)
from steps.s09_proposal.proposal import _event_row, _no_demand_row, _proposal
from steps.shared.engine.schema import IMPACT_LINK_COLUMNS, EngineConfig

_LINK_KEYS = tuple(c for c, _ in IMPACT_LINK_COLUMNS)
_PASSTHROUGH = tuple(
    k
    for k in _LINK_KEYS
    if k
    not in {
        "event_id",
        "delay_days",
        "hit",
        "t2_days",
        "t2_source",
        "delay_working_days",
        "slack_working_days",
        "customer_line_value",
    }
)


def impact_event(
    event: Row,
    links: list[Row],
    other: list[Arrival],
    cfg: EngineConfig,
    slip: Reslip | None = None,
    margin: MarginTerms = NO_TERMS,
    stock: StockReading | None = None,
) -> tuple[list[Row], Row]:
    """One event -> (impact_link rows, impact_event row). `other` = the item's other open PO
    lines (arrival, qty); `links` = the event's supply_demand_links rows; `slip` = the
    supplier's re-slip known at as_of (risk mode), see `reslip`; `margin` = the families and
    T2 terms the post-parity margin step reads (`cfg.margin_t2`, see `reference.margin`);
    `stock` = the event's stock reading (`s05.stock`), ignored unless `cfg.stock_mode` is on."""
    event_id, as_of = event["event_id"], event["as_of"]
    if cfg.stock_mode != "on":
        stock = None
    if not links:
        return [], _no_demand_row(event, stock)
    delayed, base = delayed_arrivals(event, cfg, slip)
    new_arr = arrival_date(event["new_date"], event, cfg, slip)
    horizon_end = as_of + timedelta(days=cfg.cover_horizon_days)
    on_hand = _stock_arrival(event, stock)
    d1 = set_new_completions(
        _level1(links, on_hand + other + delayed, on_hand + other + base, horizon_end)
    )
    rows = d1 + _propagate(links, d1)
    out_links = [_link_row(event_id, r, cfg, margin) for r in rows]
    proposal = _proposal(d1, out_links, event_qty(event), new_arr, bool(on_hand))
    return out_links, _event_row(event, out_links, d1, proposal, stock)


# Step 5 · Stock and other supply:
def _stock_arrival(event: Row, stock: StockReading | None) -> list[Arrival]:
    """The usable stock as one arrival on the as_of day; none when unknown or nothing is left."""
    usable = stock.usable if stock is not None else None
    return [(event["as_of"], usable)] if usable is not None and usable > 0 else []


# Step 7 · Customer orders:
def _link_row(event_id: Any, row: Row, cfg: EngineConfig, margin: MarginTerms) -> Row:
    out: Row = {k: row.get(k) for k in _PASSTHROUGH}
    out["event_id"] = event_id
    out["delay_days"] = int(row["delay_days"])
    # post-parity (#7): the reference slack minus T2; `margin_t2 = off` leaves it unchanged
    out["customer_slack"], out["t2_days"], out["t2_source"] = apply_t2(
        _customer_slack(row), row, cfg.margin_t2, margin
    )
    out["hit"] = row["delay_days"] > 0
    # post-parity: the same delay and margin in Italian working days (calendar columns unchanged)
    out["delay_working_days"] = delay_working_days(row)
    out["slack_working_days"] = slack_working_days(out["customer_slack"], row["customer_due"])
    # post-parity: the linked customer line's value (None when not in the links, e.g. old rows)
    value = row.get("customer_line_value")
    out["customer_line_value"] = float(value) if value is not None else None
    return {k: out[k] for k in _LINK_KEYS}
