# Shared (steps 3-9): engine config and the column lists of the engine tables.
# Input -> output: -> EngineConfig, columns.
# Called by: the engine and the tools.
"""Shapes shared by the reference engine modules: the config and the column lists.

Column names and order copy the reference scripts' tables (`events`, `links`, `impact_links`,
`impact_events`; docs/reference/data-contract.md Part A). Dates are DATE here (the reference's
pandas output shows TIMESTAMP for the same values).
"""

from dataclasses import dataclass
from typing import Literal

import pyarrow as pa

from steps.shared.contract.schema import BOOL, DATE, F64, I32, I64, STR

ArrivalMode = Literal["announced", "risk"]
MarginT2 = Literal["median", "p80", "off"]
"""Which T2 time term the customer margin subtracts (`reference.margin`); `off` = the reference
slack exactly (parity mode)."""
T2Source = Literal["median", "p80", "none"]
Workdays = Literal["off", "on"]
"""Ship days as calendar days (`off`, the reference, parity) or Italian working days (`on`)."""
PastDueDemand = Literal["include", "separate", "exclude"]
"""Level-1 / BOM demands needed before as_of (`EngineConfig.past_due_demand`): `include` (the
reference, parity) allocates and judges them like the others; `separate` leaves them out of the
allocation and the hit and reports them per event as "already short (not caused by this delay)";
`exclude` leaves them out entirely (no impact_links row, no count)."""
OverdueSupply = Literal["as_planned", "at_as_of"]
"""Open PO lines whose date is before as_of: `as_planned` (the reference, parity) counts them as
arrived on that past date; `at_as_of` makes every supply arrival on as_of at the earliest."""
NeedDateBasis = Literal["completion_minus_1", "production_start"]
"""Production need date: planned completion - 1 day (the reference, parity), or the order's
planned start at creation (`production_orders.d_plan_start_original`, optional column; not in the
export yet, so the option is unavailable on the real package)."""
NeedDateMoves = Literal["off", "on"]
"""`on`: a production order's planned completion becomes, per order line, the due date of the
latest Cyberplan move message (`mrp_moves`, ORDER_MOD_HIS) exported on or before as_of (and on or
after the order's creation), else `d_original`. `off` (the default): `d_original` only, and the
moves feed only the `mrp_moved` uncertainty flag (the MRP's proposal stays a separate number)."""
NeedDateLines = Literal["latest", "earliest"]
"""The component need date of a production order with several lines (the components join on the
order header, so their line is unknown): planned completion - 1 of its `latest` line (the
reference) or of its `earliest` (worst case). The planned completion (`d_plan_end`, hence the new
completion) stays the latest line either way."""
SiblingSupply = Literal["as_planned", "with_delay"]
"""Other open PO lines of the delayed item from the same supplier, due before the delayed line's
new arrival: `as_planned` (the reference) counts them on their own date; `with_delay` makes them
arrive with the delayed line (at its new arrival) in the run with the delay, on their own date in
the baseline (measured 29 Nov 2026: on the live data most such lines arrive with the late one)."""
StockMode = Literal["off", "on"]
"""`on` (the default since 27 Nov 2026): the stock on hand at the end of the as_of day
(`stock_projection`, our estimate) is one more arrival, in both runs. `off` (the reference, parity
runs only): stock is never read, unknown = 0."""
StockOverlap = Literal["unknown", "net"]
"""A PO line of the stock item partly received at as_of (its received part may be in the stock):
`unknown` = the stock is unknown (the rule before 27 Nov 2026); `net` = the stock stays known, the
delayed line's quantity is taken out of it and the other partly received lines are dropped from
the other supply (pessimistic: the package has no receipt quantity known at as_of)."""
StockItem = Literal["event", "po_line"]
"""Which item's stock is read: `po_line` = the delayed PO line's item (what arrives), `event` = the
event's item, unknown when it differs from the PO line's (the rule before 27 Nov 2026)."""
StockAgeBasis = Literal["working", "calendar"]
"""How `stock_max_age_days` counts: Italian working days (`steps.shared.workdays`, the default
since 27 Nov 2026: a weekend or a holiday bridge does not make the stock stale) or calendar days
(the rule before)."""
StockBackfill = Literal["off", "on"]
"""Read the `stock_projection` rows marked `source = 'backfilled'` (before the reconstructed
table's anchor, our estimate (backfilled)): `on`, or skip them: `off`."""
MARGIN_T2_MODES: tuple[MarginT2, ...] = ("median", "p80", "off")
T2_SOURCES: tuple[T2Source, ...] = ("median", "p80", "none")

PROPOSALS = ("accept", "ask_partial", "chase_and_reconfirm_customers", "chase")
DEMAND_SOURCES = ("as_built", "bom")
CUSTOMER_LINK_SOURCES = ("mrp", "as_built", "none", "bom", "already_shipped")
CONFIDENCES = ("high", "medium", "low")


@dataclass(frozen=True)
class EngineConfig:
    """Constants of the reference scripts (their CLI defaults and literals)."""

    arrival: ArrivalMode = "announced"
    horizon_days: int = 120  # a level-1 need date counts within [as_of - lookback, as_of + horizon]
    lookback_days: int = 7
    levels: int = 4  # sub-assembly levels to climb (as-built demand)
    parent_window_before: int = (
        7  # higher level: parent need within [child end - 7, child end + 60]
    )
    parent_window_after: int = 60
    bom_max_levels: int = 6  # where-used climb
    bom_due_extra_days: int = 30  # BOM demand: customer due within [as_of, as_of + horizon + extra]
    bom_lead_time_default: int = 14  # need = customer due - median production lead time (or this)
    # date_kind = ship: arrival = new date + ship days; 3 = the reference. The app sets it from
    # SHIP_DAYS (default 3, the reference; the confirmation check takes CONFIRMATION_SHIP_DAYS, 0).
    ship_days: int = 3
    cover_horizon_days: int = 150  # uncovered demand counts as covered at as_of + this
    reslip_min_events: int = 3  # risk mode: supplier p80 needs this many earlier events, else all
    # post-parity (#7): customer margin minus T2 (production end -> shipment) of the produced
    # item's family; `off` (the default here) = the reference slack. The app sets it from the
    # MARGIN_T2 setting (default median).
    margin_t2: MarginT2 = "off"
    # post-parity: `on` adds the ship days as Italian working days (`steps.shared.workdays`);
    # `off` (the default) = calendar days, as the reference. The app sets it from WORKDAYS.
    workdays: Workdays = "off"
    # post-parity (stock, #1): `on` (the default here AND in the app since 27 Nov 2026) reads
    # `stock_projection` (s05 `stock.py`); `off` never opens it: parity runs against silver's
    # reference pass it explicitly. The app sets it from STOCK_MODE. A balance is unknown when
    # as_of is more than `stock_max_age_days` after the table's last day. `stock_overdue`: open
    # component demand overdue at as_of takes the stock first (False only to measure that rule
    # apart).
    stock_mode: StockMode = "on"
    stock_max_age_days: int = 3
    stock_max_age_basis: StockAgeBasis = "working"
    stock_overdue: bool = True
    # overdue component demand older than this many days (need date before as_of - N) no longer
    # takes the stock first (dead lines; None = no limit, the rule before 27 Nov 2026)
    stock_overdue_max_days: int | None = 180
    # post-parity (stock always, 27 Nov 2026), the app sets them from STOCK_OVERLAP, STOCK_ITEM
    # and STOCK_BACKFILL; the defaults keep the stock known whenever it honestly can be.
    stock_overlap: StockOverlap = "net"
    stock_item: StockItem = "po_line"
    stock_backfill: StockBackfill = "on"
    # (29 Nov 2026) the warehouses whose stock production can use, normalised upper(trim); the
    # app sets it from STOCK_WAREHOUSES. Empty (the default) = every warehouse of the table. A
    # delayed line delivered to another warehouse reads no stock (`unknown_other_warehouse`).
    stock_warehouses: tuple[str, ...] = ()
    # post-parity (planner cases, 25 Nov 2026): each at its parity value here; the app sets them
    # from PAST_DUE_DEMAND (default separate), OVERDUE_SUPPLY (default at_as_of) and
    # NEED_DATE_BASIS (default completion_minus_1). See the Literal types above.
    past_due_demand: PastDueDemand = "include"
    overdue_supply: OverdueSupply = "as_planned"
    # post-parity (27 Nov 2026): other open PO lines more than this many days past d_original at
    # as_of are not counted as supply (likely dead lines); None = all counted (parity). The app
    # sets it from OVERDUE_SUPPLY_MAX_DAYS (default 60).
    overdue_supply_max_days: int | None = None
    need_date_basis: NeedDateBasis = "completion_minus_1"
    # post-parity (need dates, 29 Nov 2026): see the Literal types above; the app sets them from
    # NEED_DATE_MOVES (default off) and NEED_DATE_LINES (default latest)
    need_date_moves: NeedDateMoves = "off"
    need_date_lines: NeedDateLines = "latest"
    # post-parity (29 Nov 2026): the app sets it from SIBLING_SUPPLY, see the Literal type above
    sibling_supply: SiblingSupply = "as_planned"
    # post-parity: ship days per supplier account (normalised upper(trim)); the app sets it from
    # SHIP_DAYS_BY_SUPPLIER. A supplier not in it takes `ship_days`. Empty (default) = none.
    ship_days_by_supplier: tuple[tuple[str, int], ...] = ()


def _cols(spec: str, kind: pa.DataType) -> list[tuple[str, pa.DataType]]:
    return [(c, kind) for c in spec.split()]


# events: one row per delay event (`build_supply_demand_links.py` events + the split and re-slip
# fields `build_impact_v0.py` joins in). event_id = row_number over
# (sent_date, email_id, line_no, a, n, r); it shifts when linking changes, so the app keys
# planner decisions by `event_key` (`keys.event_key`: email + line, + PO line for order events).
EVENT_COLUMNS: tuple[tuple[str, pa.DataType], ...] = (
    ("event_id", I64),
    ("event_key", STR),
    ("email_id", STR),
    ("line_no", I32),
    ("as_of", DATE),
    *_cols("event_type event_scope match_confidence a s n r item po_supplier", STR),
    *_cols("qty_used po_qty", F64),
    ("d_original", DATE),
    ("new_date", DATE),
    ("date_kind", STR),
    ("slip_days_vs_original", I64),
    ("t_po_received", DATE),
    ("qty_now", F64),
    ("date_now", DATE),
    ("qty_later", F64),
    ("date_later", DATE),
    ("split_status", STR),
    # post-parity (value of the delay): the PO line's exported value and ordered quantity
    ("po_line_value", F64),
    ("po_line_qty", F64),
)

# links: one row per event x demand (production order at some level, or BOM demand).
LINK_COLUMNS: tuple[tuple[str, pa.DataType], ...] = (
    ("event_id", I64),
    ("as_of", DATE),
    ("delayed_item", STR),
    ("level", I32),
    *_cols("need_item demand_source pa ps pn pr prod_code prod_item", STR),
    ("prod_qty", F64),
    *_cols("p_order d_plan_start d_plan_end", DATE),
    ("subcontracted", BOOL),
    ("qty_needed", F64),
    *_cols("need_date need_date_final", DATE),
    ("partly_issued", BOOL),
    *_cols("path ca cn cr customer customer_item", STR),
    ("customer_qty", F64),
    *_cols("d_requested d_confirmed customer_due", DATE),
    ("customer_link_source", STR),
    *_cols("mrp_agrees_as_built both_links", BOOL),
    ("confidence", STR),
    *_cols("t_prod_completed t_customer_shipped", DATE),
    ("need_before_new_date", BOOL),
    # post-parity (value of the delay): the linked customer line's exported value
    ("customer_line_value", F64),
    # post-parity (need dates, 29 Nov 2026): the need date by the order's earliest and by its
    # latest line (equal on a one-line order and on BOM demand; `need_date` is one of them, by
    # NEED_DATE_LINES), the order's line count, and the need date Cyberplan's latest move known by
    # as_of implies (`mrp_moves`; null = no move). All as_of-safe.
    ("need_date_earliest", DATE),
    ("need_date_latest", DATE),
    ("plan_lines", I32),
    ("mrp_need_date", DATE),
)

# impact_links: the reference's `keep` list, plus the post-parity columns at the end: T2 (#7),
# `t2_days` subtracted from the customer margin and its `t2_source` (median / p80 / none); the
# delay and the margin in Italian working days (`delay_working_days`, `slack_working_days`).
IMPACT_LINK_COLUMNS: tuple[tuple[str, pa.DataType], ...] = (
    ("event_id", I64),
    ("as_of", DATE),
    ("level", I32),
    *_cols("need_item demand_source pa ps pn pr prod_code prod_item", STR),
    ("qty_needed", F64),
    *_cols("need_date cover_base cover_new", DATE),
    ("delay_days", I64),
    *_cols("d_plan_start d_plan_end new_completion", DATE),
    *_cols("ca cn cr customer", STR),
    ("customer_due", DATE),
    ("customer_link_source", STR),
    ("customer_slack", F64),
    ("hit", BOOL),
    ("confidence", STR),
    *_cols("t_prod_completed t_customer_shipped", DATE),
    ("t2_days", I64),
    ("t2_source", STR),
    ("delay_working_days", I64),
    ("slack_working_days", I64),
    # post-parity: the linked customer line's value as exported (EUR, no currency conversion)
    ("customer_line_value", F64),
    # post-parity (PAST_DUE_DEMAND=separate): true on a level-1 / BOM demand needed before as_of,
    # left out of the allocation and the hit ("already short, not caused by this delay"); false
    # on the others; null with `include` / `exclude`
    ("already_short", BOOL),
    # post-parity (need dates, 29 Nov 2026): see LINK_COLUMNS
    ("need_date_earliest", DATE),
    ("need_date_latest", DATE),
    ("mrp_need_date", DATE),
)

IMPACT_EVENT_COLUMNS: tuple[tuple[str, pa.DataType], ...] = (
    ("event_id", I64),
    ("as_of", DATE),
    ("item", STR),
    *_cols("demands demands_hit prod_orders_hit customer_lines_hit customers_hit", I64),
    ("short_qty", F64),
    ("worst_slack", F64),
    ("earliest_due_hit", DATE),
    ("max_delay_days", I64),
    *_cols("proposal reason", STR),
    ("partial_qty", F64),
    ("partial_by", DATE),
    ("priority", F64),
    # post-parity: the largest link delay in Italian working days
    ("max_delay_working_days", I64),
    # post-parity: value of the delay (`s09_proposal.value`), as exported, null when unknown
    ("value_customers_late", F64),
    ("value_po_delayed", F64),
    # post-parity (PAST_DUE_DEMAND=separate; null otherwise): the demands already short at as_of
    # and their quantity, never summed with the hit
    ("already_short_demands", I64),
    ("already_short_qty", F64),
    # post-parity: the latest arrival of the delayed quantity that hits no need on or after as_of
    # (the cover-safe date, our estimate); null = no demand, or no arrival in the horizon hits one
    ("accept_until", DATE),
    # post-parity (stock, #1; `s05.stock`), all null with STOCK_MODE=off: the stock the engine
    # gave to the demands (after the clamp at 0, the overdue demand and the overlap; null =
    # unknown), the balance as read (may be negative), the overdue open demand served first, the
    # day of the balance, and `ok` / `negative` / `unknown_<why>`
    *_cols("stock_qty stock_on_hand stock_overdue_qty", F64),
    ("stock_day", DATE),
    ("stock_note", STR),
    # post-parity (stock always, 27 Nov 2026): the delayed line's quantity taken out of the stock
    # because the line is partly received at as_of (STOCK_OVERLAP=net; 0 when not), and how the
    # reading was made: comma-separated flags `backfilled`, `po_line_item`,
    # `delayed_line_netted`, `other_lines_dropped` (null = read directly)
    ("stock_overlap_qty", F64),
    ("stock_basis", STR),
    # post-parity (29 Nov 2026, `s09_proposal.uncertainty`): comma-separated uncertainty flags,
    # in UNCERTAINTY_FLAGS order; null = none. An `accept` with a flag is shown "no impact found -
    # check"
    ("uncertainty", STR),
)
STOCK_EVENT_COLUMNS = (
    "stock_qty",
    "stock_on_hand",
    "stock_overdue_qty",
    "stock_day",
    "stock_note",
    "stock_overlap_qty",
    "stock_basis",
)


def arrow_schema(columns: tuple[tuple[str, pa.DataType], ...]) -> pa.Schema:
    return pa.schema(list(columns))
