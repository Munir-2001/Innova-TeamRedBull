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
StockMode = Literal["off", "on"]
"""`off` (the reference, parity): stock is never read, unknown = 0. `on`: the stock on hand at the
end of the as_of day (`stock_projection`, our estimate) is one more arrival, in both runs."""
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
    ship_days: int = 3  # date_kind = ship: arrival = new date + ship days
    cover_horizon_days: int = 150  # uncovered demand counts as covered at as_of + this
    reslip_min_events: int = 3  # risk mode: supplier p80 needs this many earlier events, else all
    # post-parity (#7): customer margin minus T2 (production end -> shipment) of the produced
    # item's family; `off` (the default here) = the reference slack. The app sets it from the
    # MARGIN_T2 setting (default median).
    margin_t2: MarginT2 = "off"
    # post-parity: `on` adds the ship days as Italian working days (`steps.shared.workdays`);
    # `off` (the default) = calendar days, as the reference. The app sets it from WORKDAYS.
    workdays: Workdays = "off"
    # post-parity (stock, #1): `on` reads `stock_projection` (s05 `stock.py`); `off` (the default
    # here AND in the app: the fixtures carry the table) never opens it. The app sets it from
    # STOCK_MODE. A balance is unknown when as_of is more than `stock_max_age_days` after the
    # table's last day. `stock_overdue`: open component demand overdue at as_of takes the stock
    # first (False only to measure that rule apart).
    stock_mode: StockMode = "off"
    stock_max_age_days: int = 3
    stock_overdue: bool = True
    # post-parity (planner cases, 25 Nov 2026): each at its parity value here; the app sets them
    # from PAST_DUE_DEMAND (default separate), OVERDUE_SUPPLY (default at_as_of) and
    # NEED_DATE_BASIS (default completion_minus_1). See the Literal types above.
    past_due_demand: PastDueDemand = "include"
    overdue_supply: OverdueSupply = "as_planned"
    need_date_basis: NeedDateBasis = "completion_minus_1"
    # post-parity: ship days per supplier account (normalised upper(trim)); the app sets it from
    # SHIP_DAYS_BY_SUPPLIER. A supplier not in it takes `ship_days`. Empty (default) = parity.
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
    # gave to the demands (after the clamp at 0 and the overdue demand; null = unknown), the
    # balance as read (may be negative), the overdue open demand served first, the day of the
    # balance, and `ok` / `negative` / `unknown_<why>`
    *_cols("stock_qty stock_on_hand stock_overdue_qty", F64),
    ("stock_day", DATE),
    ("stock_note", STR),
)
STOCK_EVENT_COLUMNS = ("stock_qty", "stock_on_hand", "stock_overdue_qty", "stock_day", "stock_note")


def arrow_schema(columns: tuple[tuple[str, pa.DataType], ...]) -> pa.Schema:
    return pa.schema(list(columns))
