# Step 9 · Proposal: the value of the delay: the customer lines that would ship late and the
#   delayed part of the PO line, in the exported line values (post-parity).
# Input -> output: impact_links rows (customer_line_value, margin) + the event (po_line_value,
#   po_line_qty, delayed qty) -> value_customers_late, value_po_delayed.
# Called by: steps/s09_proposal/proposal.py (_event_row, _no_demand_row).
"""Value of the delay (post-parity; docs/reference/data-contract.md B11). Shown next to the
proposal; the proposal, urgency and priority formulas do not read it.

- `value_customers_late` = sum of `line_value` over the DISTINCT customer lines (a, n, r) with a
  negative margin on a hit link and a POSITIVE value: several links (levels, production orders)
  to the same customer line count it once; credit / return lines (value <= 0) are not value at
  risk and are left out. No such line: 0. A late line without a value: null (unknown, never 0).
- `value_po_delayed` = PO `line_value` x delayed qty / ordered qty (`po_lines.qty`). Null when the
  value or the ordered quantity is missing or the ordered quantity is 0.

Values are taken as exported: no currency conversion (about 2% of orders are in a foreign
currency). Rounded to cents.
"""

from typing import Any

Row = dict[str, Any]


# Step 9 · Proposal:
def value_customers_late(out_links: list[Row]) -> float | None:
    """Sum of the late customer lines' positive values, each line once; null if one has no
    value."""
    values: dict[tuple[Any, Any, Any], float | None] = {}
    for r in out_links:
        if r["hit"] and (r["customer_slack"] or 0) < 0:
            value = r.get("customer_line_value")
            values[(r["ca"], r["cn"], r["cr"])] = float(value) if value is not None else None
    if any(v is None for v in values.values()):
        return None
    # credit / return lines (value <= 0) are not value at risk
    return round(sum(v for v in values.values() if v is not None and v > 0), 2)


# Step 9 · Proposal:
def value_po_delayed(event: Row, delayed_qty: float) -> float | None:
    """PO line value x delayed qty / ordered qty; null when the value or the qty is unknown."""
    value, ordered = event.get("po_line_value"), event.get("po_line_qty")
    if value is None or ordered is None or float(ordered) == 0:
        return None
    return round(float(value) * delayed_qty / float(ordered), 2)
