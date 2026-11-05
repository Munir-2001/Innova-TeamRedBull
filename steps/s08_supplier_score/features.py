# Step 8 · Supplier score: risk-model features of the open PO lines as of a Monday (no hindsight).
# Input -> output: package po_lines + receipts known at t -> feature table.
# Called by: s08_supplier_score/score.py.
"""Risk features of the open PO lines as of one Monday, from the contract package.

Mirrors silver's `build_asof_dataset.sql` for model A (`train_asof.py` BASE: no email features).
Every feature uses only what was known at `t`: supplier history from lines received before `t`,
the line's own facts, and the supplier's open load at `t`. Gaps against silver
(`docs/reference/nightly.md`):
- `frac_received_by_t`, `n_receipts_by_t`: silver reads every receipt (movmag); the package has
  only the first and last receipt and the final quantities. When `t` is on or after the export
  date the final values ARE the values at `t` and are used; before it, n = 1 if the first receipt
  is on or before `t` (else 0) and the fraction is unknown (null) after a first receipt (else 0).
- open lines: silver's training rows are received lines only; here a line is open at `t` when
  ordered on or before `t` and not fully received by `t`, excluding never-received lines closed
  with `closed_flag = 'S'` (the data dictionary's rule); `sup_open_*` counts those lines.
- the email features (model B) are not built: the card must list only `FEATURES`.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa

from steps.shared.contract import schema as cs

FEATURES = (
    "supplier_group",
    "qty",
    "line_value",
    "lt_planned_days",
    "order_month",
    "days_since_order",
    "days_to_promise",
    "lead_time_used",
    "frac_received_by_t",
    "n_receipts_by_t",
    "sup_n_all",
    "sup_late_rate_all",
    "sup_n_180",
    "sup_late_rate_180",
    "sup_mean_days_late_180",
    "sup_lt_gap_180",
    "supitem_n",
    "supitem_late_rate",
    "supitem_usual_lt",
    "lt_asked_minus_usual",
    "sup_open_lines",
    "sup_open_overdue",
)
CATEGORICAL = frozenset({"supplier_group"})
LATE_DAYS = 7  # label: received more than 7 days after d_original
HISTORY_DAYS = 180

FEATURE_SQL = f"""
WITH po AS (SELECT * FROM read_parquet($po)),
lines AS (
  SELECT supplier, item, d_order, d_original, d_received, lt_planned_days,
         date_diff('day', d_original, d_received) AS days_late,
         date_diff('day', d_original, d_received) > {LATE_DAYS} AS late
  FROM po
  WHERE received AND d_received IS NOT NULL AND d_original IS NOT NULL
    AND d_order IS NOT NULL AND qty > 0),
open_rows AS (
  SELECT p.*, date_diff('day', p.d_order, $t) AS days_since_order,
         date_diff('day', $t, p.d_original) AS days_to_promise,
         p.d_original < $t AS overdue_at_t
  FROM po p
  WHERE p.d_order <= $t AND p.d_original IS NOT NULL AND p.qty > 0
    AND (p.d_received > $t
         OR ((p.d_received IS NULL OR NOT coalesce(p.received, false))
             AND p.closed_flag IS DISTINCT FROM 'S'))),
recent AS (SELECT *, d_received >= $t - INTERVAL {HISTORY_DAYS} DAY AS in_window
           FROM lines WHERE d_received < $t),
sup_hist AS (
  SELECT supplier, count(*) AS sup_n_all, avg(late::INT) AS sup_late_rate_all,
         count(*) FILTER (WHERE in_window) AS sup_n_180,
         avg(late::INT) FILTER (WHERE in_window) AS sup_late_rate_180,
         avg(days_late) FILTER (WHERE in_window) AS sup_mean_days_late_180,
         median(date_diff('day', d_order, d_received) - lt_planned_days)
           FILTER (WHERE in_window) AS sup_lt_gap_180
  FROM recent GROUP BY supplier),
supitem_hist AS (
  SELECT supplier, item, count(*) AS supitem_n, avg(late::INT) AS supitem_late_rate,
         median(date_diff('day', d_order, d_received)) AS supitem_usual_lt
  FROM recent GROUP BY supplier, item),
sup_load AS (
  SELECT supplier, count(*) AS sup_open_lines,
         count(*) FILTER (WHERE overdue_at_t) AS sup_open_overdue
  FROM open_rows GROUP BY supplier)
SELECT o.a, o.s, o.n, o.r,
       o.supplier_group, o.qty, o.line_value, o.lt_planned_days,
       month(o.d_order) AS order_month, o.days_since_order, o.days_to_promise,
       o.days_since_order / greatest(o.lt_planned_days, 1) AS lead_time_used,
       CASE WHEN $live THEN coalesce(o.qty_received, 0) / o.qty
            WHEN o.d_first_receipt <= $t THEN NULL ELSE 0 END AS frac_received_by_t,
       CASE WHEN $live THEN coalesce(o.n_receipts, 0)
            WHEN o.d_first_receipt <= $t THEN 1 ELSE 0 END AS n_receipts_by_t,
       sh.sup_n_all, sh.sup_late_rate_all, sh.sup_n_180, sh.sup_late_rate_180,
       sh.sup_mean_days_late_180, sh.sup_lt_gap_180,
       si.supitem_n, si.supitem_late_rate, si.supitem_usual_lt,
       o.lt_planned_days - si.supitem_usual_lt AS lt_asked_minus_usual,
       sl.sup_open_lines, sl.sup_open_overdue
FROM open_rows o
LEFT JOIN sup_hist sh ON sh.supplier = o.supplier
LEFT JOIN supitem_hist si ON si.supplier = o.supplier AND si.item = o.item
LEFT JOIN sup_load sl ON sl.supplier = o.supplier
WHERE $include_overdue OR NOT o.overdue_at_t
ORDER BY o.a, o.s, o.n, o.r
"""  # noqa: S608 - only constants are interpolated; values are bound parameters


@dataclass(frozen=True)
class FeatureRows:
    keys: list[tuple[str, str, str, str]]
    table: pa.Table  # one column per name in FEATURES, rows in `keys` order


def build_features(data_dir: Path, t: date, *, include_overdue: bool, live: bool) -> FeatureRows:
    """Features of every PO line open at `t` (`live`: t on/after the export date)."""
    po = data_dir / cs.CONTRACT_DIR / cs.PO_LINES.file
    params = {"po": str(po), "t": t, "live": live, "include_overdue": include_overdue}
    with duckdb.connect() as con:
        table: pa.Table = con.sql(FEATURE_SQL, params=params).to_arrow_table()
    keys = list(zip(*(table.column(c).to_pylist() for c in cs.PO_KEY), strict=True))
    return FeatureRows(keys=keys, table=table.select(list(FEATURES)))
