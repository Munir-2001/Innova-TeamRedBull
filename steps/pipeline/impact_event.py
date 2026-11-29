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

Post-parity (planner cases, 25 Nov 2026; each a setting, parity value = the reference exactly):
- `overdue_supply = at_as_of`: every supply arrival (other open lines, the delayed line with and
  without the delay, the stock) is on as_of at the earliest: an open line past its date has not
  arrived, so it cannot have covered anything before as_of.
- `past_due_demand = separate | exclude`: level-1 / BOM demands needed before as_of are left out
  of the allocation and the hit (stock unknown: they are short whatever this delay does).
  `separate` keeps them as impact_links rows with `already_short` and counts them per event;
  `exclude` drops them.
- `accept_until` (always): the latest arrival of the delayed quantity that hits no need on or
  after as_of (`s09_proposal.accept_until`).
"""

from datetime import date, timedelta
from typing import Any

from steps.s04_new_date.arrival import (
    Arrival,
    Reslip,
    Row,
    arrival_date,
    delayed_arrivals,
    event_qty,
)
from steps.s05_stock_and_other_supply.shortage import _level1, is_level1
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
from steps.s09_proposal.accept_until import accept_until
from steps.s09_proposal.proposal import _event_row, _no_demand_row, _proposal
from steps.s09_proposal.uncertainty import flags_text, uncertainty_flags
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
        "already_short",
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
    siblings: list[Arrival] | None = None,
) -> tuple[list[Row], Row]:
    """One event -> (impact_link rows, impact_event row). `other` = the item's other open PO
    lines (arrival, qty); `links` = the event's supply_demand_links rows; `slip` = the
    supplier's re-slip known at as_of (risk mode), see `reslip`; `margin` = the families and
    T2 terms the post-parity margin step reads (`cfg.margin_t2`, see `reference.margin`);
    `stock` = the event's stock reading (`s05.stock`), ignored unless `cfg.stock_mode` is on;
    `siblings` = the part of `other` from the delayed line's supplier (`cfg.sibling_supply`)."""
    event_id, as_of = event["event_id"], event["as_of"]
    if cfg.stock_mode != "on":
        stock = None
    if not links:
        return [], _no_demand(event, stock)
    delayed, base = delayed_arrivals(event, cfg, slip)
    new_arr = arrival_date(event["new_date"], event, cfg, slip)
    horizon_end = as_of + timedelta(days=cfg.cover_horizon_days)
    on_hand = _stock_arrival(event, stock)
    siblings = list(siblings or [])
    if cfg.overdue_supply == "at_as_of":
        other, delayed, base, siblings = (
            _not_before(a, as_of) for a in (other, delayed, base, siblings)
        )
        new_arr = max(new_arr, as_of)
    judged, past = _split_past_due(links, as_of, cfg)
    if not judged and not past:  # PAST_DUE_DEMAND=exclude dropped every demand
        return [], _no_demand(event, stock)
    # the siblings come with the late line only when it is late: a what-if on the original date
    # (or an anticipation) leaves them on their own date
    late = new_arr > max((on for on, _ in base), default=new_arr)
    planned, slipped = other, (_with_delay(other, siblings, new_arr) if late else other)
    run_other = slipped if cfg.sibling_supply == "with_delay" else planned
    d1 = set_new_completions(
        _level1(judged, on_hand + run_other + delayed, on_hand + other + base, horizon_end)
    )
    rows = d1 + _propagate(judged, d1)
    out_links = [_link_row(event_id, r, cfg, margin) for r in rows + past]
    proposal = _proposal(d1, out_links, event_qty(event), new_arr, bool(on_hand))
    until = accept_until(d1, on_hand + other, delayed, as_of, horizon_end)
    out_event = _event_row(event, out_links, d1, proposal, stock, until)
    out_event["uncertainty"] = flags_text(
        uncertainty_flags(
            event,
            d1,
            new_arr,
            _hits(d1),
            _hits_with(judged, [], run_other + delayed, other + base, horizon_end)
            if on_hand
            else None,
            _hits_with(
                judged,
                on_hand,
                (planned if run_other is slipped else slipped) + delayed,
                other + base,
                horizon_end,
            )
            if slipped != planned
            else None,
        )
    )
    if cfg.past_due_demand == "separate":
        out_event["already_short_demands"] = len(past)
        out_event["already_short_qty"] = sum(float(r["qty_needed"] or 0) for r in past)
    return out_links, out_event


# Step 9 · Proposal:
def _no_demand(event: Row, stock: StockReading | None) -> Row:
    row = _no_demand_row(event, stock)
    row["uncertainty"] = flags_text(uncertainty_flags(event, [], event["as_of"], 0, None))
    return row


def _hits(d1: list[Row]) -> int:
    return sum(1 for r in d1 if r["delay_days"] > 0)


# Step 9 · Proposal:
def _hits_with(
    judged: list[Row],
    on_hand: list[Arrival],
    supply: list[Arrival],
    base: list[Arrival],
    horizon_end: date,
) -> int:
    """Level-1 demands hit with another supply in the run with the delay (the baseline is
    unchanged): no stock (`stock_decisive`), the sibling lines treated the other way
    (`supply_uncertain`)."""
    return _hits(_level1(judged, on_hand + supply, on_hand + base, horizon_end))


# Step 5 · Stock and other supply:
def _with_delay(other: list[Arrival], siblings: list[Arrival], new_arr: date) -> list[Arrival]:
    """`other` with the lines from the delayed line's supplier due before the new arrival moved to
    the new arrival (SIBLING_SUPPLY=with_delay: they come with the late line). `siblings` is a
    part of `other` (same tuples); each is moved once."""
    left = list(siblings)
    out: list[Arrival] = []
    for on, qty in other:
        if (on, qty) in left and on < new_arr:
            left.remove((on, qty))
            out.append((new_arr, qty))
        else:
            out.append((on, qty))
    return out


# Step 5 · Stock and other supply:
def _not_before(arrivals: list[Arrival], as_of: date) -> list[Arrival]:
    """OVERDUE_SUPPLY=at_as_of: an arrival dated before as_of has not happened; it comes on as_of
    at the earliest."""
    return [(max(on, as_of), qty) for on, qty in arrivals]


# Step 5 · Stock and other supply:
def _split_past_due(
    links: list[Row], as_of: date, cfg: EngineConfig
) -> tuple[list[Row], list[Row]]:
    """(judged links, already-short rows). With PAST_DUE_DEMAND=include (parity) every link is
    judged. Otherwise a level-1 / BOM demand needed before as_of is not judged: with `separate` it
    comes back as a row with no cover, no delay and `already_short`, with `exclude` it is dropped.
    Higher levels are kept: they get their delay from the judged level-1 rows only."""
    if cfg.past_due_demand == "include":
        return links, []
    judged, past = [], []
    for r in links:
        if is_level1(r) and r["need_date"] is not None and r["need_date"] < as_of:
            past.append(r)
        else:
            judged.append(r)
    if cfg.past_due_demand == "exclude":
        return judged, []
    rows = []
    for r in past:
        row = dict(r)
        row.update(cover_new=None, cover_base=None, delay_days=0, already_short=True)
        rows.append(row)
    return judged, set_new_completions(rows)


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
    # post-parity: PAST_DUE_DEMAND=separate marks the demands already short at as_of
    out["already_short"] = (
        bool(row.get("already_short")) if cfg.past_due_demand == "separate" else None
    )
    return {k: out[k] for k in _LINK_KEYS}
