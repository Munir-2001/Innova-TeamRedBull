# Step 3 · PO line: the delay events of the package, each on its PO line, with the item and the
#   split fields of the line.
# Input -> output: delay_events + po_lines in DuckDB -> the engine's `events` table.
# Called by: steps/pipeline (via shared/engine/run.py), shared/data/contract_data.py.
"""The reference `events` table, ported from silver's `build_supply_demand_links.py`
(docs/silver/2026-10-30/pipeline), plus the split fields `build_impact_v0.py` joins back in, and
(post-parity) the PO line's `line_value` and `qty` for the value of the delay, and the stable
`event_key` (`shared.engine.keys`) next to the row-number `event_id`."""

import duckdb
import pyarrow as pa

from steps.shared.engine.keys import event_key_of
from steps.shared.engine.schema import EVENT_COLUMNS
from steps.shared.engine.sql import _same, _shape


# Step 3 · PO line:
def build_events(con: duckdb.DuckDBPyConnection) -> pa.Table:
    """The reference `events` table (+ the split fields `build_impact_v0.py` joins back in)."""
    sql = f"""
        SELECT row_number() OVER (ORDER BY d.sent_date, d.email_id, d.line_no, d.a, d.n, d.r)
                 AS event_id,
               d.email_id, d.line_no, d.sent_date AS as_of, d.event_type, d.event_scope,
               d.match_confidence, d.a, d.s, d.n, d.r, coalesce(d.item, p.item) AS item,
               d.po_supplier, d.qty_used, d.po_qty, d.d_original, d.new_date, d.date_kind,
               d.slip_days_vs_original, d.d_received AS t_po_received,
               x.qty_now, x.date_now, x.qty_later, x.date_later, x.split_status,
               -- post-parity (value of the delay): the PO line's value and ordered quantity
               p.line_value AS po_line_value, p.qty AS po_line_qty
        FROM delay_events d
        LEFT JOIN po_lines p ON {_same("p", "d", ("a", "s", "n", "r"))}
        LEFT JOIN (SELECT DISTINCT ON (email_id, line_no, a, s, n, r) * FROM delay_events) x
          ON x.email_id = d.email_id AND x.line_no = d.line_no
         AND {_same("x", "d", ("a", "s", "n", "r"))}
        ORDER BY event_id"""  # noqa: S608
    table = con.sql(sql).to_arrow_table()
    keys = pa.array([event_key_of(row) for row in table.to_pylist()], pa.string())
    return _shape(table.append_column("event_key", keys), EVENT_COLUMNS)
