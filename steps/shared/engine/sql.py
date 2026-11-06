# Shared · SQL helpers of the engine: code joins with upper(trim()), the Cyberplan ERPDOC of a
#   production order, the cast of a result to its contract column list.
# Called by: s03_po_line/events.py, s05_stock_and_other_supply/supply.py,
#   s06_production_orders/demand.py and bom.py, s07_customer_orders/customer_links.py,
#   steps/pipeline/build_links.py.
"""SQL fragments shared by the engine's DuckDB steps. Codes are always compared with
upper(trim()) (contract rule)."""

import pyarrow as pa

from steps.shared.engine.schema import arrow_schema

Columns = tuple[tuple[str, pa.DataType], ...]
HEADER = ("a", "s", "n")  # production-order header: components join on it, not on the line `r`


def _eq(*pairs: str) -> str:
    """Join condition on codes: `upper(trim(l)) = upper(trim(r))` for every "l=r" pair."""
    parts = []
    for pair in pairs:
        left, right = pair.split("=")
        parts.append(f"upper(trim({left})) = upper(trim({right}))")
    return " AND ".join(parts)


def _same(left: str, right: str, cols: tuple[str, ...] = HEADER) -> str:
    return _eq(*(f"{left}.{c}={right}.{c}" for c in cols))


def _prod13(a: str, n: str) -> str:
    """The Cyberplan ERPDOC of a production order: 'H' + account + 8-digit number."""
    return f"'H' || upper(trim({a})) || lpad(upper(trim({n})), 8, '0')"


def _shape(table: pa.Table, columns: Columns) -> pa.Table:
    return table.select([c for c, _ in columns]).cast(arrow_schema(columns))
