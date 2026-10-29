# Data contract: data machine → follow-up app (v1, draft 28 Oct 2026)

The app runs on a laptop with **synthetic data**. Real data and the LLM run on a separate **data machine**, which exports the tables below. The app imports only these tables. The synthetic generator writes exactly the same files, columns and types, so the same import code runs on both. The replay rules in §11 apply to every table.

Types are DuckDB/Parquet types. `DATE` means a date with no time. Keys are `VARCHAR`, even when they look numeric. **R** = required (non-null), **O** = optional (may be null or absent).

---

## 0. Package layout and rules for every table

```
$DATA_DIR/contract/
  MANIFEST.json
  po_lines.parquet
  production_orders.parquet
  production_components.parquet
  production_customer_links.parquet
  customer_lines.parquet
  delay_events.parquet
  supply_demand_links.parquet
  risk_scores.parquet
  stock_projection.parquet      (optional: if it is absent, the app runs in stock-unknown mode)
  reference/suppliers.parquet   (optional)
  reference/items.parquet       (optional)
```

`MANIFEST.json` contains:
- `contract_version`: "1"
- `export_date`: the last date the data covers
- `synthetic`: true or false
- `generated_at`
- `row_counts` per file

The importer refuses the package (with a clear error, before writing anything) if any of these is true:
- the contract version is wrong
- a required file or column is missing
- a type is wrong
- a key is duplicated
- an enum value is unknown
- a row count differs from the manifest

**Keys**
- PO line, production order and customer line are each identified by `(a, s, n, r)`: year, series, number, line.
- A column prefix says which kind a key belongs to (`prod_a`, `cust_a`, …).
- `order_code` is display-only and is never used as a key.
- Supplier and customer are ERP account codes (8 digits, `VARCHAR`).

**Replay (`as_of`)**
- Every fact is either dated with the day it became known (`known_on`, `sent_at`, `as_of`) or is an event date the app filters with `≤ as_of`. §11 lists the rule per table.
- End-state columns (shipped, received, completed) must only be used through those filters.

**Personal data**
- No email text, subjects, sender addresses or people's names in any table.
- Supplier and customer **names** are only in the optional `reference/` files. The app shows them and never logs them.

**Dates are never changed by the app.** MRP/need dates and customer dates are read-only inputs. Supplier promises and suggested actions live in the app's own Postgres tables.

---

## 1. `po_lines`: one row per purchase-order line

| Column | Type | | Meaning |
|---|---|---|---|
| a, s, n, r | VARCHAR | R | PO line key (unique) |
| order_code | VARCHAR | O | display code |
| supplier | VARCHAR | R | supplier account |
| supplier_group | VARCHAR | R | first 4 digits of the account (1901 / 1902 / 1906) |
| item | VARCHAR | R | item code |
| warehouse | VARCHAR | O | receiving warehouse |
| qty | DOUBLE | R | ordered quantity |
| unit | VARCHAR | O | unit of measure |
| closed_flag | VARCHAR | O | ERP flag (`S`, `C`, null) |
| d_order | DATE | R | order date |
| d_original | DATE | R | first planned delivery date (current v1 need date) |
| d_due | DATE | O | current ERP delivery date, **end state** (only usable when `as_of ≥ export_date`) |
| d_need_mrp | DATE | O | MRP need date, **once Innova names the field**. Until then, `need_date` comes from the setting `need_date_field` (default `d_original`) |
| d_first_receipt | DATE | O | first receipt |
| d_received | DATE | O | last receipt (the line counts as received when `d_received ≤ as_of`) |
| qty_received | DOUBLE | O | received quantity, end state |

There are no prices or values. The app does not need them.

## 2. `production_orders`: one row per production order

| Column | Type | | Meaning |
|---|---|---|---|
| a, s, n, r | VARCHAR | R | production order key (unique) |
| order_code | VARCHAR | O | display code |
| product | VARCHAR | R | item produced |
| qty | DOUBLE | R | quantity to produce |
| account | VARCHAR | O | `19010001` = internal, otherwise a subcontractor |
| subcontracted | BOOLEAN | O | |
| d_order | DATE | R | created on (the order is known from this date) |
| d_plan_start | DATE | R | planned start |
| d_plan_end | DATE | R | planned completion |
| lead_wd | INTEGER | O | production lead time in working days (default `d_plan_end − d_plan_start`) |
| d_completed | DATE | O | actual completion, end state |
| closed_flag | VARCHAR | O | |

## 3. `production_components`: component requirements per production order

| Column | Type | | Meaning |
|---|---|---|---|
| prod_a, prod_s, prod_n, prod_r | VARCHAR | R | production order key |
| component | VARCHAR | R | item consumed |
| qty_required | DOUBLE | R | quantity required |
| d_needed | DATE | R | date the component is needed |
| warehouse | VARCHAR | O | |
| d_issued | DATE | O | last issue to production, end state |
| qty_issued | DOUBLE | O | end state |

Key: (prod key, component). Duplicates are summed by the data machine before export.

## 4. `production_customer_links`: production order → customer line

| Column | Type | | Meaning |
|---|---|---|---|
| prod_a, prod_s, prod_n, prod_r | VARCHAR | R | production order |
| cust_a, cust_s, cust_n, cust_r | VARCHAR | R | customer line served |
| qty | DOUBLE | O | quantity committed (null = whole order) |
| source | VARCHAR | R | `as_built` / `pegging` |
| known_on | DATE | R | date the link existed (≥ both orders' `d_order`) |

## 5. `customer_lines`: one row per customer order line

| Column | Type | | Meaning |
|---|---|---|---|
| a, s, n, r | VARCHAR | R | customer line key (unique) |
| order_code | VARCHAR | O | display code |
| customer | VARCHAR | R | customer account |
| item | VARCHAR | R | item sold |
| qty | DOUBLE | R | |
| d_order | DATE | R | order date |
| d_requested | DATE | R | date requested by the customer |
| d_confirmed | DATE | O | date confirmed to the customer |
| d_confirmed_known_on | DATE | O | date the confirmation was given (null = treat it as known from `d_order`) |
| d_shipped | DATE | O | last shipment, end state |
| qty_shipped | DOUBLE | O | end state |
| closed_flag | VARCHAR | O | |

Customer due date = `d_confirmed` if it is known by as_of, otherwise `d_requested`.

## 6. `delay_events`: what a supplier email announces (one row per event × PO line)

Extracted on the data machine (rules + local LLM). The app does not re-read the emails.

| Column | Type | | Meaning |
|---|---|---|---|
| event_id | VARCHAR | R | unique (`email_id` + sequence) |
| email_id | VARCHAR | R | reference to the source email (no text) |
| sent_at | TIMESTAMPTZ | R | email time; known from `sent_at::DATE` |
| supplier | VARCHAR | R | supplier account the event is about |
| a, s, n, r | VARCHAR | O | PO line, when resolved to a line |
| order_a, order_s, order_n | VARCHAR | O | PO header, when only the order is known … |
| item | VARCHAR | O | … plus the item. The row must have either (a,s,n,r) or (order key + item) |
| qty | DOUBLE | O | quantity the event is about (null = the whole open line) |
| unit | VARCHAR | O | |
| old_date | DATE | O | date the supplier moves away from |
| new_date | DATE | O | new date announced |
| date_kind | VARCHAR | R | `ship` / `arrival` / `unknown`. A forwarder ETA is `arrival` |
| qty_now | DOUBLE | O | partial split: quantity shipped or available now … |
| date_now | DATE | O | … on this date |
| qty_later | DOUBLE | O | remaining quantity … |
| date_later | DATE | O | … on this date |
| event_type | VARCHAR | R | dictionary §4 enum (`delay_notice`, `new_delivery_date`, `partial_delivery`, `shipping_notice`, `arrival_notice`, `order_confirmation`, `anticipation`, …) |
| reason_category | VARCHAR | R | dictionary §4 enum (`none_stated` when absent) |
| link_confidence | VARCHAR | R | `high` / `medium` / `low` (email → PO line) |
| link_method | VARCHAR | O | dictionary §2 methods |
| extraction_confidence | DOUBLE | O | 0–1 |
| extractor | VARCHAR | R | `rules` / `llm:<model>:<prompt_version>` |

Rules the data machine applies before export:
- `new_date` must fall within [order − 60 d, order + 730 d], otherwise it is null.
- If `qty_now` is set, `qty_later` and `date_later` must also be set.
- `qty_now + qty_later` must be at most the open quantity.

## 7. `supply_demand_links`: which demand a PO line serves

| Column | Type | | Meaning |
|---|---|---|---|
| a, s, n, r | VARCHAR | R | supply (PO line) |
| demand_kind | VARCHAR | R | `production_order` / `customer_line` (direct resale) |
| demand_a, demand_s, demand_n, demand_r | VARCHAR | R | production order or customer line key |
| item | VARCHAR | R | component / item linked |
| qty | DOUBLE | R | quantity of this supply allocated to this demand |
| need_date | DATE | R | when the demand needs it (`d_needed` for production) |
| source | VARCHAR | R | `as_built` (from what was actually issued, hindsight) / `bom` (BOM explosion of open orders) / `pegging` (ERP/MRP pegging) |
| confidence | VARCHAR | R | `high` / `medium` / `low` |
| known_on | DATE | R | first date the link could be known (`as_built` = the later of the two orders' `d_order`) |

The app does **not** require this table to be a complete allocation. Where it is missing, the impact engine allocates by item and need date itself (from `production_components`) and labels the result with source `bom`.

## 8. `risk_scores`: late-risk score per PO line per scoring date

| Column | Type | | Meaning |
|---|---|---|---|
| as_of | DATE | R | scoring date (uses only data known then) |
| a, s, n, r | VARCHAR | R | PO line |
| p_late | DOUBLE | R | **calibrated** probability of a delivery more than 7 days late (0–1) |
| model_version | VARCHAR | R | |
| top_reasons | VARCHAR[] | O | up to 3 reason codes, ordered (e.g. `supplier_history`, `lead_time_short`, `promise_slipped`) |

Key: (as_of, a, s, n, r). The app uses the latest `as_of ≤` the replay date. Today's `predictions_test.parquet` maps to a single scoring date (its order date) with `model_version = "xgb_order_time_v1"`.

## 9. `stock_projection` (future): projected stock per item per day

| Column | Type | | Meaning |
|---|---|---|---|
| snapshot_on | DATE | R | date the projection was computed (known on) |
| item | VARCHAR | R | |
| warehouse | VARCHAR | R | `*` = all warehouses |
| day | DATE | R | projected day |
| on_hand | DOUBLE | R | projected on-hand at the start of the day, before the day's demand |
| safety_stock | DOUBLE | O | |

**Stock-unknown mode.** This mode is used when:
- the file is absent, or
- an item has no rows for the latest snapshot ≤ as_of.

In this mode the app assumes zero free stock: every demand for the item that falls after the original arrival counts as affected, and each result is flagged `stock_unknown`. With a projection, a shortage exists only where `on_hand − safety_stock` falls below the cumulative demand.

## 10. Reference (optional)

- `reference/suppliers.parquet`: supplier, supplier_group, name, language (`it` / `en`), do_not_chase BOOLEAN
- `reference/items.parquet`: item, description, unit

---

## 11. Replay rules per table (what the app may read as of a date)

| Table | Known when |
|---|---|
| po_lines | row: `d_order ≤ as_of`; received: `d_received ≤ as_of`; `d_due`: only if `as_of ≥ export_date` |
| production_orders | `d_order ≤ as_of`; completed: `d_completed ≤ as_of` |
| production_components | with its production order; issued: `d_issued ≤ as_of` |
| production_customer_links / supply_demand_links | `known_on ≤ as_of` |
| customer_lines | `d_order ≤ as_of`; confirmation: `d_confirmed_known_on ≤ as_of`; shipped: `d_shipped ≤ as_of` |
| delay_events | `sent_at::DATE ≤ as_of` |
| risk_scores | latest `as_of ≤` replay date |
| stock_projection | latest `snapshot_on ≤ as_of` |

## 12. Where each table comes from on the data machine (today's export)

| Contract table | Source today | Gap |
|---|---|---|
| po_lines | `innova_analytics.duckdb` po_lines (drop price columns) | `d_need_mrp` unknown (open question 1) |
| production_orders | production_orders | — |
| production_components | production_components | — |
| production_customer_links | prod_to_customer | no `known_on`; use the later `d_order` |
| customer_lines | customer_lines | no `d_confirmed_known_on` |
| delay_events | email_llm_notes + email_order_links + annotations | partial splits (`qty_now/later`) and `date_kind` are not extracted yet; needs a prompt change |
| supply_demand_links | derived as_built (the app's Phase 1 rule) | no pegging/BOM export yet |
| risk_scores | model/predictions_test.parquet | single scoring date; no reasons; calibration to confirm |
| stock_projection | — | no stock data in the export → stock-unknown mode |
