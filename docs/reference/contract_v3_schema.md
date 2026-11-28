# Contract v3 schema (generated from `contract/schema.py`)

Schema only, no data. Generated with `innova-agent contract-schema`; do not edit by hand.

## Package layout

- Folder `$DATA_DIR/contract/`: one Parquet file per table and `MANIFEST.json`.
- Every table below is required unless marked optional.
- Column names are exact. Extra columns are ignored. Column order does not matter.
- Types are the Parquet types DuckDB reports; accepted: VARCHAR: VARCHAR; DOUBLE: DOUBLE; BIGINT: BIGINT, HUGEINT; INTEGER: INTEGER; DATE: DATE; BOOLEAN: BOOLEAN.
- `key` columns: unique together, never null or empty (`s` may be `''`).
- `required` columns: never null; DOUBLE never NaN; VARCHAR never empty after trim.
- `allowed values`: the column holds only these values (null allowed unless required).
- Dates are DATE (no time). Codes are compared with `upper(trim())`.

## MANIFEST.json

A JSON object with exactly these fields (other fields are ignored):

| field | type | rule |
|---|---|---|
| contract_version | string | must equal `"3"` |
| synthetic | boolean | `false` for the real export |
| export_date | string | ISO date, e.g. `2026-10-31`; no row is dated after it |
| run_date | string | optional: ISO date the nightly export ran (its as_of) |
| data_through | string or null | optional: latest order / receipt / completion / shipment date not after `run_date`; never after `export_date` |
| row_counts | object | table name → row count, one entry per table present |

```json
{
  "contract_version": "3",
  "synthetic": false,
  "export_date": "2026-10-31",
  "row_counts": {"delay_events": 816, "po_lines": 123456, "...": 0}
}
```

## Checks the reader runs (`contract.reader.check_package`)

1. Manifest present, valid JSON object, version equal, fields as above.
2. Every non-optional table file present.
3. Every listed column present with the listed type (an `optional column` may be absent: it is read as all null).
4. Key columns not null, unique together; required columns not null.
5. Enum columns hold only the allowed values; `>= 0` columns hold no negative value; every DATE lies in 1900-01-01 .. 2100-12-31 (send null, not a placeholder); every non-null `date text` value parses as `TRY_CAST(left(x, 10) AS DATE)` (ISO `YYYY-MM-DD`, a time may follow) and every `number text` value as a DOUBLE (decimal point, no comma).
6. Row count of each table equals `row_counts[table]`.
7. Links below: rows whose parent is missing are reported as warnings (not fatal).

All problems are reported together; nothing is read before the check passes.

## Links checked for orphans

| child table | child columns | parent table | parent columns |
|---|---|---|---|
| delay_events | (a, s, n, r) | po_lines | (a, s, n, r) |
| production_components | (a, s, n) | production_orders | (a, s, n) |
| prod_to_customer | (a, s, n, r) | production_orders | (a, s, n, r) |
| prod_to_customer | (ic_a, ic_n, ic_r) | customer_lines | (a, n, r) |
| risk_scores | (a, s, n, r) | po_lines | (a, s, n, r) |

## Tables

- `delay_events`
- `po_lines`
- `production_orders`
- `production_components`
- `customer_lines`
- `prod_to_customer`
- `supplier_item_leadtimes`
- `mrp_pegging`
- `mrp_moves`
- `item_master`
- `bom_header`
- `bom_line`
- `stock_projection` (optional)
- `risk_scores` (optional)
- `supplier_profile` (optional)
- `time_terms` (optional)
- `email_bodies` (optional)
- `email_ids` (optional)

## delay_events

File `contract/delay_events.parquet`. Key: (email_id, line_no, a, s, n, r).

| column | type | rule | allowed values |
|---|---|---|---|
| email_id | VARCHAR | key |  |
| line_no | INTEGER | key |  |
| sent_date | DATE | required |  |
| event_type | VARCHAR | required | acknowledgement, anticipation, arrival_notice, cancellation, delay_notice, new_delivery_date, order_confirmation, other, partial_delivery, quality_issue, question_or_info, shipping_notice, solicitation |
| selection_reason | VARCHAR |  | change_of_plan, error_pattern, v1_quoted_history, v2_error |
| sender_role | VARCHAR | required | forwarder, internal, supplier |
| reason_category | VARCHAR |  | admin_payment, customer_request, customs, documentation_missing, holidays_closure, logistics, material_shortage, minimum_quantity, none, other, production_capacity, quality_rework, strike, weather_force_majeure |
| affects_delivery | BOOLEAN |  |  |
| supplier_tag | VARCHAR |  |  |
| order_number_raw | VARCHAR |  |  |
| order_number | VARCHAR |  |  |
| order_n | INTEGER |  |  |
| order_years | VARCHAR |  |  |
| item | VARCHAR |  |  |
| supplier_item_code | VARCHAR |  |  |
| quantity | DOUBLE |  |  |
| unit | VARCHAR |  |  |
| qty_status | VARCHAR |  | in_text, none, not_in_text |
| old_date | DATE |  |  |
| new_date_model | DATE |  |  |
| new_date | DATE | required |  |
| date_status | VARCHAR |  | explicit, relative_ok, relative_recomputed |
| new_date_weekend | BOOLEAN |  |  |
| date_kind | VARCHAR | required | arrival, ship, unknown |
| qty_now | DOUBLE |  |  |
| date_now | DATE |  |  |
| qty_later | DOUBLE |  |  |
| date_later | DATE |  |  |
| split_status | VARCHAR | required | copy_removed, none, partial_fields, split |
| item_raw | VARCHAR |  |  |
| item_fix | VARCHAR |  |  |
| event_scope | VARCHAR | required | line, order |
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| po_supplier | VARCHAR | required |  |
| po_qty | DOUBLE |  |  |
| d_order | DATE |  |  |
| d_original | DATE |  |  |
| d_received | DATE |  |  |
| n_candidates | BIGINT |  |  |
| po_after_email | BOOLEAN |  |  |
| match_level | VARCHAR |  | item_any_supplier_multi, item_any_supplier_unique, item_main_supplier_unique, llm_order, llm_order+rule_link, order_level_llm, order_level_rule, rule_link, supplier_item_multi, supplier_item_qty, supplier_item_unique, thread_link |
| match_confidence | VARCHAR | required | high, medium |
| slip_days_vs_original | BIGINT |  |  |
| actual_minus_new_date | BIGINT |  |  |
| qty_above_po | BOOLEAN |  |  |
| qty_scope | VARCHAR |  | line, mismatch, none, not_in_text, number_format_fix, open_total, order_line, po_item_total |
| qty_used | DOUBLE | required, >= 0 |  |

## po_lines

File `contract/po_lines.parquet`. Key: (a, s, n, r).

| column | type | rule | allowed values |
|---|---|---|---|
| order_code | VARCHAR |  |  |
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| supplier | VARCHAR | required |  |
| supplier_group | VARCHAR | required |  |
| item | VARCHAR | required |  |
| warehouse | VARCHAR |  |  |
| qty | DOUBLE | required, >= 0 |  |
| price | DOUBLE |  |  |
| line_value | DOUBLE |  |  |
| closed_flag | VARCHAR |  | C, S |
| d_order | DATE | required |  |
| d_original | DATE | required |  |
| d_due | DATE |  |  |
| d_first_receipt | DATE |  |  |
| d_received | DATE |  |  |
| n_receipts | BIGINT |  |  |
| qty_received | DOUBLE |  |  |
| lt_planned_days | BIGINT |  |  |
| lt_actual_days | BIGINT |  |  |
| days_late_vs_original | BIGINT |  |  |
| days_late_vs_due | BIGINT |  |  |
| received | BOOLEAN |  |  |
| late_vs_original | BOOLEAN |  |  |
| late_vs_due | BOOLEAN |  |  |
| date_changed | BOOLEAN |  |  |
| date_pushed_out | BOOLEAN |  |  |
| days_moved | BIGINT |  |  |
| partial_delivery | BOOLEAN |  |  |
| short_quantity | BOOLEAN |  |  |

Never empty: a real export always has rows here.

## production_orders

File `contract/production_orders.parquet`. Key: (a, s, n, r).

| column | type | rule | allowed values |
|---|---|---|---|
| order_code | VARCHAR |  |  |
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| account | VARCHAR |  |  |
| subcontracted | BOOLEAN |  |  |
| item | VARCHAR | required |  |
| warehouse | VARCHAR |  |  |
| qty | DOUBLE | required, >= 0 |  |
| closed_flag | VARCHAR |  | C, S |
| d_order | DATE | required |  |
| d_plan_start | DATE |  |  |
| d_plan_end | DATE |  |  |
| d_original | DATE | required |  |
| d_due | DATE |  |  |
| d_first_receipt | DATE |  |  |
| d_completed | DATE |  |  |
| qty_produced | DOUBLE |  |  |
| days_late_vs_original | BIGINT |  |  |
| days_late_vs_due | BIGINT |  |  |
| late_vs_original | BOOLEAN |  |  |
| date_changed | BOOLEAN |  |  |

Never empty: a real export always has rows here.

## production_components

File `contract/production_components.parquet`. Key: (a, s, n, r).

| column | type | rule | allowed values |
|---|---|---|---|
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| production_order | VARCHAR | required |  |
| component | VARCHAR | required |  |
| qty_required | DOUBLE | required, >= 0 |  |
| d_needed | DATE | required |  |
| d_first_issue | DATE |  |  |
| d_issued | DATE |  |  |
| qty_issued | DOUBLE |  |  |
| days_issue_vs_needed | BIGINT |  |  |

Never empty: a real export always has rows here.

## customer_lines

File `contract/customer_lines.parquet`. Key: (a, s, n, r).

| column | type | rule | allowed values |
|---|---|---|---|
| order_code | VARCHAR |  |  |
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| customer | VARCHAR | required |  |
| item | VARCHAR | required |  |
| warehouse | VARCHAR |  |  |
| qty | DOUBLE | required, >= 0 |  |
| price | DOUBLE |  |  |
| line_value | DOUBLE |  |  |
| closed_flag | VARCHAR |  | C, S |
| d_order | DATE | required |  |
| d_requested | DATE |  |  |
| d_confirmed | DATE |  |  |
| d_original | DATE |  |  |
| d_due | DATE |  |  |
| d_first_shipment | DATE |  |  |
| d_shipped | DATE |  |  |
| n_shipments | BIGINT |  |  |
| qty_shipped | DOUBLE |  |  |
| days_late_vs_requested | BIGINT |  |  |
| days_late_vs_confirmed | BIGINT |  |  |
| days_late_vs_original | BIGINT |  |  |
| days_late_vs_due | BIGINT |  |  |
| confirmed_minus_requested | BIGINT |  |  |
| shipped | BOOLEAN |  |  |
| late_vs_requested | BOOLEAN |  |  |
| late_vs_confirmed | BOOLEAN |  |  |
| date_changed | BOOLEAN |  |  |
| date_pushed_out | BOOLEAN |  |  |
| partial_delivery | BOOLEAN |  |  |

Never empty: a real export always has rows here.

Each row needs at least one of (d_original, d_requested) not null.

## prod_to_customer

File `contract/prod_to_customer.parquet`. Key: (a, s, n, r, ic_a, ic_n, ic_r).

| column | type | rule | allowed values |
|---|---|---|---|
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| ic_type | VARCHAR |  | R |
| ic_a | VARCHAR | key |  |
| ic_n | VARCHAR | key |  |
| ic_r | VARCHAR | key |  |

## supplier_item_leadtimes

File `contract/supplier_item_leadtimes.parquet`. Key: (supplier, item).

| column | type | rule | allowed values |
|---|---|---|---|
| supplier | VARCHAR | key |  |
| item | VARCHAR | key |  |
| received_lines | BIGINT | required |  |
| median_lt_planned | DOUBLE |  |  |
| median_lt_actual | DOUBLE |  |  |
| p80_lt_actual | DOUBLE | required |  |
| lt_gap_days | DOUBLE |  |  |
| pct_late | DOUBLE |  |  |

## mrp_pegging

File `contract/mrp_pegging.parquet`. Key: (ID).

| column | type | rule | allowed values |
|---|---|---|---|
| ID | VARCHAR | key |  |
| ERPDOC | VARCHAR |  |  |
| CORDER | VARCHAR |  |  |
| ITEM_CODE | VARCHAR | required |  |
| M_B | VARCHAR | required | D, M, X |
| QTY | VARCHAR | required, number text |  |
| STDATE | VARCHAR | date text |  |
| DUEDATE | VARCHAR | required, date text |  |
| EXPDATE | VARCHAR | required, date text |  |

## mrp_moves

File `contract/mrp_moves.parquet`. Key: (ID).

| column | type | rule | allowed values |
|---|---|---|---|
| ID | VARCHAR | key |  |
| CODE | VARCHAR | required |  |
| CORDER | VARCHAR |  |  |
| ITEM_CODE | VARCHAR | required |  |
| QTY | VARCHAR | required, number text |  |
| STDATE | VARCHAR | date text |  |
| DUEDATE | VARCHAR | required, date text |  |
| EXPDATE | VARCHAR | required, date text |  |

## item_master

File `contract/item_master.parquet`. Key: (ar_codart).

| column | type | rule | allowed values |
|---|---|---|---|
| ar_codart | VARCHAR | key |  |
| ar_coddb | VARCHAR |  |  |
| ar_tipo | VARCHAR |  |  |
| ar_makebuy | VARCHAR |  |  |
| ar_forn | VARCHAR |  |  |
| ar_forn2 | VARCHAR |  |  |
| ar_codappr | VARCHAR |  |  |
| ar_unmis | VARCHAR |  |  |
| ar_famprod | VARCHAR | optional column |  |

Never empty: a real export always has rows here.

## bom_header

File `contract/bom_header.parquet`. Key: (db_coddb).

| column | type | rule | allowed values |
|---|---|---|---|
| db_coddb | VARCHAR | key |  |
| db_fantasma | VARCHAR |  | N, S |
| db_verscorr | VARCHAR |  |  |

Never empty: a real export always has rows here.

## bom_line

File `contract/bom_line.parquet`. Key: (md_coddb, md_codfigli, md_dtinval, md_riga).

| column | type | rule | allowed values |
|---|---|---|---|
| md_coddb | VARCHAR | key |  |
| md_riga | VARCHAR | key |  |
| md_codfigli | VARCHAR | key |  |
| md_quant | VARCHAR | number text |  |
| md_unmis | VARCHAR |  |  |
| md_sfrido | VARCHAR |  |  |
| md_dtinval | VARCHAR | key, date text |  |
| md_dtfival | VARCHAR | date text |  |
| md_ritardo | VARCHAR |  |  |

Never empty: a real export always has rows here.

## stock_projection

File `contract/stock_projection.parquet` (optional: may be absent). Key: (snapshot_on, item, warehouse, day).

| column | type | rule | allowed values |
|---|---|---|---|
| snapshot_on | DATE | key |  |
| item | VARCHAR | key |  |
| warehouse | VARCHAR | key |  |
| day | DATE | key |  |
| on_hand | DOUBLE | required |  |
| safety_stock | DOUBLE |  |  |
| source | VARCHAR | optional column | backfilled, reconstructed |

## risk_scores

File `contract/risk_scores.parquet` (optional: may be absent). Key: (as_of, a, s, n, r, scored_by).

| column | type | rule | allowed values |
|---|---|---|---|
| as_of | DATE | key |  |
| a | VARCHAR | key |  |
| s | VARCHAR | key |  |
| n | VARCHAR | key |  |
| r | VARCHAR | key |  |
| p_late | DOUBLE | required |  |
| expected_slip_days | DOUBLE |  |  |
| top_reasons | VARCHAR |  |  |
| scored_by | VARCHAR | key | tuned_train_only, v2_final_in_sample |
| model_version | VARCHAR | required |  |

## supplier_profile

File `contract/supplier_profile.parquet` (optional: may be absent). Key: (supplier).

| column | type | rule | allowed values |
|---|---|---|---|
| supplier | VARCHAR | key |  |
| language | VARCHAR | required | de, en, es, fr, it |

## time_terms

File `contract/time_terms.parquet` (optional: may be absent). Key: (family).

| column | type | rule | allowed values |
|---|---|---|---|
| family | VARCHAR | key |  |
| t2_median_days | DOUBLE | required, >= 0 |  |
| t2_p80_days | DOUBLE | required, >= 0 |  |
| n_links | BIGINT | >= 0 |  |

## email_bodies

File `contract/email_bodies.parquet` (optional: may be absent). Key: (email_id).

| column | type | rule | allowed values |
|---|---|---|---|
| email_id | VARCHAR | key |  |
| body | VARCHAR | required |  |

## email_ids

File `contract/email_ids.parquet` (optional: may be absent). Key: (email_id).

| column | type | rule | allowed values |
|---|---|---|---|
| email_id | VARCHAR | key |  |
| message_key | VARCHAR | required |  |
