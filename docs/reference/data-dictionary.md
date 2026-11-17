# Data dictionary for the Innova follow-up app

Generated 26 Oct 2026 from the real files in `DATA_DIR` (= `~/Downloads/Innova_Work`). Column names and types are exact (from `DESCRIBE`). No data values are included.
Tags: **[official]** from Innova · **[verified]** checked in the data · **[inferred]** our interpretation, to confirm with Innova.

---

## 1. Files in DATA_DIR

| File | What | Rows |
|---|---|---|
| `innova_analytics.duckdb` | analytics DB built from the ERP export (read-only for the app) | see §3 |
| `emails/emails.parquet` | parsed planning-team mailbox | 35,827 |
| `emails/email_annotations.parquet` | rule-based annotation per email | 35,825 |
| `emails/email_order_links.parquet` | email → PO links | 21,467 |
| `emails/email_po_timeline.parquet` / `po_email_story.parquet` | link × PO line, ordered timeline | 64,080 |
| `emails/po_email_features.parquet` | per PO line email features (pre-receipt only) | 92,600 |
| `emails/email_llm_notes.parquet` (+ `.duckdb`) | local-LLM reading per supplier email (run in progress, final ≈ 11.4k) | 9,224 now |
| `model/predictions_test.parquet` | late-risk scores, test period only (PO lines ordered Apr–Dec 2025) | 31,140 |

Data period: orders Jan 2024 – 30 Dec 2025; last receipt 31 Dec 2025. All dates are DATE unless stated.

---

## 2. Keys, joins, definitions [verified]

- **PO line key:** `(a, s, n, r)` = year, series, order number, line. `order_code` is a DISPLAY code only (no series) and is not unique (1,443 duplicates) — never use it as a key. In some email tables the line column is called `line`. `s` is already trimmed in the analytics DB (in the raw ERP it was space-padded). `order_code` = display code, e.g. `O202500006485 /25`.
- **Supplier:** 8-digit ERP account, e.g. `1901xxxx` (value removed 11 Nov 2026: a real account). Group = first 4 digits (`supplier_group`): 1901 / 1902 / 1906 [inferred: domestic / foreign-Far East / special]. Accounts can share the last 4 digits across groups (e.g. `1901xxxx` and `1902xxxx` with the same `xxxx`; values removed 11 Nov 2026).
- **Email → supplier:** sender addresses are anonymised as `FORNITORE_xxxx@redacted.invalid`; `xxxx` = last 4 digits of the account → `email_annotations.supplier`. Account 19013047 sends ~10k emails about POs of other suppliers (agent/forwarder) [inferred].
- **Email → PO:** `email_order_links (email_id → a, s, n [, items])`, `method` ∈ {order_word_number, po_yy_format, thread_inheritance, supplier_item_open}, `confidence` ∈ {high, medium, low}. Links are at PO level (a, s, n); `items` narrows to lines. A re-link step (planned) will add ~50% more links.
- **PO line → production → customer:** `production_components.component` = item consumed by production order `(a,s,n,r)`; `prod_customer_chain` gives per production order the customer line served and how many components were supplied late.
- **Actual date** = document date of the warehouse document that fulfilled the line; a line is "received" at its last receipt.
- **Late** = more than 7 days after the reference date. `days_late_* = actual − reference` (positive = late).
- **PO dates on `po_lines`:**
  - `d_order` order date
  - `d_original` first promised/planned delivery date on the line (ERP `mo_datconsor`)
  - `d_due` current delivery date (ERP `mo_datcons`, overwritten when re-planned)
  - `d_first_receipt`, `d_received` first / last receipt
  - **MRP need date:** not a separate field in the export. App v1 uses `need_date = d_original` and `erp_current_date = d_due`. Better proxy where available: earliest `production_components.d_needed` for the same item after `d_order` [to confirm with Innova which ERP field is the MRP date and where planners store the supplier-confirmed date].
- **closed_flag** (ERP `mo_flevas`): `S` = closed (91,358 lines, of which 5,424 closed without any receipt); `C` = 1,242 lines, 1,216 never received, ordered from Jan 2024 to Dec 2025 [meaning unknown — likely "not closed / still open" or force-closed; confirm].

### Open lines at an `as_of` date (for replay)
Recommended definition: `d_order <= as_of AND (d_received > as_of OR (d_received IS NULL AND closed_flag = 'C'))`; exclude `closed_flag='S' AND d_received IS NULL` (closed without receipt, close date unknown).
Lines open at as_of AND received later (clean, verifiable set):

| as_of | open & received later |
|---|---|
| 2024-06-30 | 3,152 |
| 2024-12-31 | 2,851 |
| 2025-03-31 | 3,332 |
| 2025-06-30 | 3,146 |
| 2025-09-30 | 3,026 |
| 2025-11-30 | 2,057 |

Suggested Phase 1 acceptance dates: **2025-06-30, 2025-09-30** (inside the model test period, so risk scores exist) and **2025-03-31** (no scores, tests the no-score path). Very few lines are open at the export end date, so never use "today" for checks.

---

## 3. Analytics DB tables (`innova_analytics.duckdb`)

### po_lines (92,600) — one row per purchase-order line
order_code:VARCHAR, a:VARCHAR, s:VARCHAR, n:VARCHAR, r:VARCHAR, supplier:VARCHAR, supplier_group:VARCHAR, item:VARCHAR, warehouse:VARCHAR, qty:DOUBLE, price:DOUBLE, line_value:DOUBLE, closed_flag:VARCHAR, d_order:DATE, d_original:DATE, d_due:DATE, d_first_receipt:DATE, d_received:DATE, n_receipts:HUGEINT, qty_received:DOUBLE, lt_planned_days:BIGINT, lt_actual_days:BIGINT, days_late_vs_original:BIGINT, days_late_vs_due:BIGINT, received:BOOLEAN, late_vs_original:BOOLEAN, late_vs_due:BOOLEAN, date_changed:BOOLEAN, date_pushed_out:BOOLEAN, days_moved:BIGINT, partial_delivery:BOOLEAN, short_quantity:BOOLEAN
Note: `d_due`, `d_received`, `days_*`, `late_*`, `received`, `date_changed` describe the END state (export date). In replay they must not be shown as known before they happened: use `d_received <= as_of` etc. `d_due` history is not in the export (overwritten), so the promise history comes from emails.

### production_orders (92,771)
order_code, a, s, n, r, account, subcontracted:BOOLEAN, item, warehouse, qty:DOUBLE, closed_flag, d_order, d_plan_start, d_plan_end, d_original, d_due, d_first_receipt, d_completed, qty_produced:DOUBLE, days_late_vs_original:BIGINT, days_late_vs_due:BIGINT, late_vs_original:BOOLEAN, date_changed:BOOLEAN
`account = 19010001` = internal production [inferred]; otherwise subcontractor.

### production_components (4,309,920) — component requirement per production order
a, s, n, r, production_order:VARCHAR, component:VARCHAR, qty_required:DOUBLE, d_needed:DATE, d_first_issue:DATE, d_issued:DATE, qty_issued:DOUBLE, days_issue_vs_needed:BIGINT

### prod_to_customer (80,930)
a, s, n, r, ic_type, ic_a, ic_n, ic_r — production order → customer order line it is committed to.

### prod_customer_chain (92,771) — production order with supply impact and customer outcome
prod_order, a, s, n, r, product, subcontracted:BOOLEAN, prod_due, d_completed, prod_days_late:BIGINT, prod_late7:BOOLEAN, n_components:BIGINT, n_components_late_supply:BIGINT, max_days_component_late:BIGINT, late_suppliers:VARCHAR, customer_line:VARCHAR, customer:VARCHAR, d_requested, d_confirmed, d_shipped, cust_days_late_vs_requested:BIGINT, cust_days_late_vs_confirmed:BIGINT, cust_late7_requested:BOOLEAN, cust_late7_confirmed:BOOLEAN

### customer_lines (130,817)
order_code, a, s, n, r, customer, item, warehouse, qty, price, line_value, closed_flag, d_order, d_requested, d_confirmed, d_original, d_due, d_first_shipment, d_shipped, n_shipments:HUGEINT, qty_shipped, days_late_vs_requested, days_late_vs_confirmed, days_late_vs_original, days_late_vs_due, confirmed_minus_requested, shipped:BOOLEAN, late_vs_requested:BOOLEAN, late_vs_confirmed:BOOLEAN, date_changed:BOOLEAN, date_pushed_out:BOOLEAN, partial_delivery:BOOLEAN

### supplier_scorecard (516)
supplier, supplier_group, lines:BIGINT, received_lines:BIGINT, items:BIGINT, total_value:DOUBLE, pct_late_vs_original:DOUBLE, pct_late_vs_due:DOUBLE, median_days_late:DOUBLE, p90_days_late:DOUBLE, pct_date_changed:DOUBLE, pct_partial:DOUBLE, median_lt_planned:DOUBLE, median_lt_actual:DOUBLE
Computed over the whole period (not as_of-aware). For replay, recompute from po_lines with `d_received <= as_of`.

Other tables (not needed for v1): order_lines, done_by_orderline, supplier_item_leadtimes, po_errors, validation, build_info, emails (same as parquet), email_annotations, email_order_links, po_email_features.

---

## 4. Email tables

### emails (35,827)
email_id:INTEGER, message_id, thread_id, labels, sent_at:TIMESTAMP WITH TIME ZONE, sender, recipients, cc, subject, in_reply_to, n_attachments:INTEGER, attachments, body (≤20k chars), size:BIGINT, error
Contains supplier/people names and free text → never log or snapshot `body`, `sender`, `subject`.

### email_annotations (35,825) — rules pass
email_id:BIGINT, thread_id, sent_at:TIMESTAMP_NS, direction (`supplier_to_innova` / `innova_to_supplier` / other), supplier_tag, supplier, subject, po_refs, n_po_refs, item_refs, dates_mentioned, weeks_mentioned, event_type, event_quote, reason_category, reason_quote, n_attachments, attachments, linked_po:BOOLEAN, note

### email_order_links (21,467)
email_id:BIGINT, thread_id, a, s, n, items, method, confidence

### email_po_timeline / po_email_story (64,080) — link × PO line
timeline: email_id, sent_at, direction, event_type, reason_category, reason_quote, dates_mentioned, a, s, n, method, confidence, line, supplier, item, d_order, d_original, d_due, d_received, days_late_vs_original, days_before_receipt, days_after_original_promise, erp_change
story: a, s, n, line, supplier, item, d_order, d_original, d_due, d_received, days_late_vs_original, email_id, sent_at, direction, event_type, reason_category, method, confidence, days_before_receipt, note

### email_llm_notes (local LLM, one row per supplier email; latest reading)
email_id:INTEGER, model, event_type, reason_category, reason_summary (English, 1 sentence; may contain people's names), new_delivery_date:DATE, order_numbers ('|'-separated, weak), item_codes ('|'-separated), affects_delivery (yes/no/unclear), confidence:DOUBLE, raw_json, processed_at:TIMESTAMP, prompt_version (v1/v2), n_context, top_chars
event_type ∈ order_confirmation, new_delivery_date, delay_notice, shipping_notice, arrival_notice, partial_delivery, anticipation, solicitation, cancellation, quality_issue, question_or_info, other.
reason_category ∈ material_shortage, production_capacity, logistics_transport, customs, weather_force_majeure, strike, quality_rework, holidays_closure, customer_request, admin_payment, documentation_missing, minimum_quantity, none_stated, other.
Known issues (cleanup pending): ~2.5% implausible years in new_delivery_date; some confirmations-with-changes labelled order_confirmation; acknowledgements/attachment-only labelled solicitation; forwarder/customs/marketing senders mixed in. Validation: email dates within 7 days of the real receipt in 74% of matched cases vs 49% for the ERP original date.
Supplier promise from email = `new_delivery_date` where event_type ∈ {order_confirmation, new_delivery_date, delay_notice, shipping_notice, arrival_notice, partial_delivery, anticipation} and affects_delivery ≠ 'no'; usable only from `sent_at <= as_of`.

---

## 5. Model scores

### model/predictions_test.parquet (31,140) — PO lines ordered Apr–Dec 2025
a, s, n, r, order_code, supplier, item, d_order:TIMESTAMP, d_original:TIMESTAMP, d_received:TIMESTAMP, target_late7:BIGINT, target_days_late:BIGINT, p_late_order_time:FLOAT (score using only info at order time), p_late_with_emails:FLOAT (adds email features — uses emails up to receipt, so NOT replay-safe), pred_days_late:FLOAT
**Join on the full line key `(a, s, n, r)`** (regenerated 27 Oct with the key; unique per row). Do NOT join on `order_code` alone: it omits the series `s`, so 1,443 codes are shared by two PO lines. The previous file is kept as `predictions_test_v1_ordercode_only.parquet` (join there on order_code + supplier + item). For replay use `p_late_order_time` only. No scores for lines ordered before Apr 2025 (training/validation period) → show "no score". A replay-safe scorer that recomputes as of a date is planned.

---

## 6. ERP codes (for labels in the UI) [official]
Document types used: O purchase order, M delivery note received, L immediate invoice received, R customer order, B delivery note issued, A immediate invoice issued, H production order, Y production component detail, T production receipt, U issue to production. Full list in the project doc `data-dictionary.md`.

## 7. Open questions (do not guess in code; make configurable)
1. Which ERP field is the MRP need date for a PO line; where is the supplier-confirmed date stored; is it overwritten on change.
2. Meaning of `closed_flag = 'C'`.
3. Account groups 1901/1902/1906; intermediary accounts (19013047).
4. Lines closed without receipt (5,424): cancelled or received under another document.

## 8. Item master and bill of materials (VM export, 29 Oct 2026) [verified counts]
Source: three SQL Server views of the UNITN database on the Innova VM, exported with SSMS ("Save Results As" CSV,
headers, Retain CR/LF off), kept as originals in `raw/vm_export_2026-10-29/` (UTF-8 with BOM, CRLF, `NULL` written
as the text NULL) and converted with `pipeline/csv_to_parquet.py` to `~/Downloads/<view>_clean.parquet`, all
columns text like the other clean files. Compare keys with `upper(trim(...))`: SQL Server ignores trailing spaces
and case, DuckDB does not (with that rule the BOM join reproduces the VM figures 189,422 / 189,289 / 189,422).

| file | rows | cols | content |
|---|---|---|---|
| artico_clean.parquet | 88,906 | 367 | item master, one row per item (`ar_codart` unique; `codditt` INNOVA/Innova) |
| distbas_clean.parquet | 36,639 | 9 | BOM headers, one row per BOM code `db_coddb` |
| movdis_clean.parquet | 188,153 | 66 | BOM lines: parent BOM `md_coddb` -> child item `md_codfigli` |

Links: `artico.ar_coddb -> distbas.db_coddb -> movdis.md_coddb`. 37,209 items carry a BOM code; 36,961 distinct
codes, so a few BOMs are shared by more than one item (join fan-out). movdis references 36,640 codes, distbas has
36,639 (one orphan). Child items: `movdis.md_codfigli -> artico.ar_codart`.

Key columns (artico): `ar_codart` item; `ar_coddb` BOM code (literal NULL for 50,872 items, blank for 825);
`ar_tipo` item type (0: 75k, NULL 11k, 4, 2, 1 - meaning to confirm); `ar_makebuy` make/buy; `ar_forn` main
supplier (436 distinct), `ar_forn2` second supplier; `ar_codappr` probably the preferential material planner (7
values: 0, 128, 154, 145, 329, 323, 153 - to confirm with Innova); `ar_ggrior` planned lead time in days - 0 for all
88,906 items (empty, do not use); `ar_minord` minimum order qty; `ar_scomin` / `ar_scomax` min/max stock.
distbas: `db_coddb`, `db_fantasma` (S for 33,287 of 36,639 headers: a BOM flagged S is exploded through, its
children are issued to the production order; N = the sub-assembly itself is issued - verified on 2025 orders),
`db_verscorr` current version (one value only).
movdis: `md_coddb`, `md_codfigli`, `md_quant` qty per parent, `md_unmis` unit, `md_sfrido` scrap (0 everywhere),
`md_dtinval` / `md_dtfival` validity (start 1900-01-01..2025-12-19; end 2024-01-01..2999-12-31; 172,016 lines
open-ended), `md_ritardo` offset days.

BOM vs as-built check (2025 production orders, single-line orders, BOM lines valid on the order date, phantom-aware
explosion): 99.0% of the issued Y components are in the exploded BOM; 91.1% of exploded BOM components were
issued; 27% of orders match exactly. Differences: optional/variant BOM lines not issued (168k lines, a third of
them issued in other orders of the same item), non-phantom sub-assemblies listed where their children were issued
(15.5k), version/date validity (~330), ~17k issued components not in any BOM version (substitutes or manual
additions, 1%). Use for orders not yet released: BOM explosion gives the component list; quantities and options
need the as-built history of the same item.

Open: Cyberplan history views CYB_EXP_CORDER_HIS / ORDER_BUY_HIS / ORDER_MOD_HIS / ORDER_NEW_HIS exist on the VM
but the unitn login has no access to the CYBER database; SQL password for a scripted export pending.

## 9. Delay events (model/delay_events.duckdb, built by pipeline/build_delay_events.py)
Rebuildable from emails/email_llm_v3.duckdb + innova_analytics.duckdb + artico_clean.parquet (`--run-id`, `--out`).
- `delay_lines`: one row per v3 extracted line. Cleaned values (`order_number`, `unit` without "null" strings;
  `new_date` = model value, confirmed or recomputed in code, `new_date_model` = raw model value; `date_status`
  explicit / relative_ok / relative_recomputed / not_confirmed / not_in_text / none; `split_status` split /
  copy_removed / partial_fields / none; `qty_status` in_text / not_in_text / none), the matched PO line
  (`a, s, n, r`, `po_supplier`, `po_qty`, `d_order`, `d_original`, `d_received`), `match_level`
  (llm_order+rule_link, llm_order, rule_link, supplier_item_unique, supplier_item_multi, item_any_supplier_unique,
  item_any_supplier_multi, none:<reason>), `match_confidence` high/medium/low, `n_candidates`,
  `slip_days_vs_original` = new_date - d_original, `actual_minus_new_date` = d_received - new_date (back-test only),
  `qty_above_po`.
- `delay_events`: subset with high/medium match and a confirmed new date (the input of the impact chain).
- `match_summary`: lines/emails per match level.
Matching rule: same Innova item, PO line ordered on/before the email date and not fully received at that date;
preference LLM order number confirmed by the rule linker > LLM order > rule link > same supplier (last 4 digits of
the account = email tag) > any supplier; ties broken by closeness of d_original to the email's old date.
Join keys: (a, s, n, r) to po_lines; email_id to emails / llm_v3_runs.

## 10. Cyberplan history (VM export, 29 Oct 2026) [verified counts and links]
Source: views innova.CYB_EXP_*_HIS in UNITN (data in CYBERPLAN_FRT), SSMS CSV export kept in
`raw/cyberplan_2026-10-29/`, converted to `~/Downloads/CYB_EXP_<view>_clean.parquet` (all text; every cell checked
identical to the CSV). EXPDATE = date of the Cyberplan export. These are the action messages Cyberplan exported to
the ERP on each date (about 50-200 rows per date), not a full plan snapshot. STATUS = 4 almost everywhere.

| view | rows | export dates | content | link to our data |
|---|---|---|---|---|
| CYB_EXP_ORDER_BUY_HIS | 7,139 | 135 (2024-10-23..2025-12-29) | purchase proposals: ITEM_CODE, QTY, DUEDATE (MRP need date), USER_CHAR01 O/R/$ | ERPDOC = PO number (O + year + 8 digits, no line): 5,598 of 5,759 O-documents are our POs; 5,496 also match PO + item. DUEDATE = po_lines.d_original for all 7,133 matched lines |
| CYB_EXP_ORDER_MOD_HIS | 5,084 | 217 (2024-02-06..2026-03-30) | move up / postpone messages for production orders (M_B = M): STDATE, DUEDATE, QTY, WORKCENTER | CODE = production order code (H... /line): 4,900 in production_orders; CORDER = customer order line (R... /line): 4,807 of 4,817 in customer_lines |
| CYB_EXP_ORDER_NEW_HIS | 63,380 | 366 (2024-02-05..2025-12-30) | new orders proposed: M_B M (make) 62,070 / D 1,280 / X 30; STDATE, DUEDATE, QTY, WORKCENTER | ERPDOC = production order created (H + year + 8 digits): 61,358 of 62,907 in production_orders, DUEDATE = d_original; CORDER = customer order line: 60,579 of 61,053 in customer_lines (pegging) |
| CYB_EXP_CORDER_HIS | 84,047 | 414 (2024-02-08..2026-10-02) | customer order lines as seen by Cyberplan: DUEDATE, EVAD_STOCK (1 = served from stock, 10,088 rows) | CODE = ERPDOC = customer order line: 83,277 in customer_lines |

Key facts: (1) d_original on PO lines and production orders IS the Cyberplan due date at creation (MRP need date at
the time) - answers open question "which field is the MRP need date" for the creation moment. (2) NEW_HIS gives the
MRP pegging production order -> customer order line; it agrees with our as-built prod_to_customer links for 59,057 of
60,619 distinct pairs (97.4%). (3) MOD_HIS shows when Cyberplan asked to move a production order, i.e. the MRP's
own reaction to delays. Codes: compare with trim(); PO/production numbers in ERPDOC have no line suffix.

## 11. Supply-demand links (model/supply_demand_links.duckdb, built by pipeline/build_supply_demand_links.py)
- `events`: delay events with event_id and as_of (= email date); item from the PO line for order-level events.
- `links`: one row per event x demand. demand_source as_built (production order component line, level 1..4 via
  sub-assemblies) or bom (open customer line without production order, BOM where-used, need date = customer due -
  median item production lead time). Production order (pa, ps, pn, pr, prod_code, prod_item), p_order, d_plan_start
  (launch), d_plan_end (= production_orders.d_original, planned completion), qty_needed, need_date,
  need_before_new_date, customer line (ca, cn, cr, customer, customer_due = confirmed else requested),
  customer_link_source mrp / as_built / bom / none / already_shipped, confidence high / medium / low.
  t_prod_completed, t_customer_shipped = truth for the backtest only.
- `event_summary`: per event counts (prod_orders, customer_lines, before the new date), earliest need and due date.
- `checks`: coverage, source mix, leak checks.
Note: production_orders.d_plan_start = d_plan_end in this export; use d_original as planned completion.

## 12. Email -> PO links v2 (model/relink.duckdb, built by pipeline/relink_emails.py)
`email_order_links` with the v1 columns (email_id, thread_id, a, s, n, items, method, confidence). Methods:
order_number_date (high: "ordine N del dd/mm/yyyy" -> PO with that number and order date, any supplier),
po_yy_format (YY/N not part of a date), order_word_number, supplier_item_open (kept from v1 when no explicit
reference), thread_inheritance. `link_diff` = v1 vs v2 per method; `stats` = coverage, tag -> account test.
Use with build_delay_events.py --links-db model/relink.duckdb. The v1 table in innova_analytics.duckdb is unchanged.

## 13. Impact v0 (model/impact_v0.duckdb, model/impact_v0_risk.duckdb, built by pipeline/build_impact_v0.py)
- `impact_links`: per event x demand: need_date, cover_base / cover_new (allocation with the delayed line on time /
  delayed), delay_days (extra days short caused by the delay), new_completion, customer_slack (< 0 = late), hit.
- `impact_events`: per event KPIs (demands_hit, prod_orders_hit, customer_lines_hit, customers_hit, short_qty,
  worst_slack, earliest_due_hit, max_delay_days), proposal (accept / ask_partial / chase_and_reconfirm_customers /
  chase), reason (one sentence, generated), partial_qty, partial_by, priority.
- `backtest`: first back-test numbers. Stock = 0 (unknown) in both files; _risk = arrival + supplier p80 re-slip.
