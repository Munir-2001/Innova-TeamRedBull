# Step 5 · Stock and other supply: the item's other open PO lines at as_of, at their original
#   date, for their open quantity.
# Input -> output: events + po_lines in DuckDB -> other supply per event (event_id, arr, qty).
# Called by: shared/engine/run.py, shared/data/contract_data.py.
"""The `other` supply query of silver's `build_impact_v0.py` (docs/silver/2026-10-30/pipeline),
with the post-parity open-qty fix."""

import duckdb
import pyarrow as pa

from steps.shared.engine.sql import Columns, _eq, _same, _shape

OTHER_SUPPLY_COLUMNS: Columns = (
    ("event_id", pa.int64()),
    ("arr", pa.date32()),
    ("qty", pa.float64()),
)
SAME_SUPPLIER = (("same_supplier", pa.bool_()),)
"""post-parity (29 Nov 2026): the line is from the delayed line's supplier (`sibling_supply`)."""
_KNOWN_RECEIPT = "CASE WHEN p.d_received <= e.as_of THEN coalesce(p.qty_received, 0) ELSE 0 END"
"""Received qty known at as_of: the export's cumulative receipt, once its last receipt is in."""
PARTLY_RECEIVED = (
    "p.d_first_receipt <= e.as_of AND (p.d_received IS NULL OR p.d_received > e.as_of)"
)
"""A first receipt known at as_of and the last one not yet: the only receipt fact the replay may
read before the line is fully received (also `stock.py`'s overlap rule)."""


# Step 5 · Stock and other supply:
def other_supply(
    con: duckdb.DuckDBPyConnection,
    events: pa.Table,
    *,
    flag_partly_received: bool = False,
    max_overdue_days: int | None = None,
    flag_same_supplier: bool = False,
) -> pa.Table:
    """Open PO lines for the event item at as_of, other than the delayed line, at their original
    date, for their open qty (post-parity fix, docs/reference/post-parity/open-qty.md).

    Receipts follow the ContractData rule: `qty_received` (and `closed_flag`) are known only once
    the last receipt `d_received` is on or before as_of. So a line whose last receipt is after
    as_of, or that has none, supplies its full qty; a line received by as_of supplies
    `qty - qty_received` while it is short and not closed (`closed_flag <> 'S'`), and drops out
    once fully received or closed. The reference multiplied the receipt by 0 and dropped every
    line received by as_of, short or not.

    `flag_partly_received` adds the column `partly_received`: the line's first receipt is on or
    before as_of and its last one is not (`PARTLY_RECEIVED`), so its received part may be
    in the stock; the runners drop those rows when the stock reading says so (STOCK_OVERLAP=net).

    `max_overdue_days` (OVERDUE_SUPPLY_MAX_DAYS, 27 Nov 2026): a line more than that many days past
    its original date at as_of is not supply (on the live data such lines are mostly never
    received: likely dead); None = every open line counts (parity).

    `flag_same_supplier` adds the column `same_supplier`: the line's supplier is the delayed
    line's (`po_supplier`), compared with upper(trim()) (the sibling lines, `sibling_supply`)."""
    con.register("events", events)
    flag = (
        f", coalesce({PARTLY_RECEIVED}, false) AS partly_received" if flag_partly_received else ""
    )
    if flag_same_supplier:
        flag += (
            ", coalesce(upper(trim(p.supplier)) = upper(trim(e.po_supplier)), false)"
            " AS same_supplier"
        )
    age = (
        f" AND p.d_original >= e.as_of - {int(max_overdue_days)}"
        if max_overdue_days is not None
        else ""
    )
    sql = f"""
        SELECT e.event_id, p.d_original AS arr, p.qty - {_KNOWN_RECEIPT} AS qty{flag}
        FROM events e JOIN po_lines p ON {_eq("p.item=e.item")}
        WHERE p.d_order <= e.as_of
          AND (p.d_received IS NULL OR p.d_received > e.as_of
               OR (coalesce(upper(trim(p.closed_flag)), '') <> 'S'
                   AND coalesce(p.qty_received, 0) < p.qty))
          AND NOT ({_same("p", "e", ("a", "s", "n", "r"))}){age}
        ORDER BY ALL"""  # noqa: S608
    columns = OTHER_SUPPLY_COLUMNS + (
        (("partly_received", pa.bool_()),) if flag_partly_received else ()
    )
    columns += SAME_SUPPLIER if flag_same_supplier else ()
    return _shape(con.sql(sql).to_arrow_table(), columns)
