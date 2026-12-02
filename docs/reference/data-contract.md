# Data contract: silver Mac → app (v3, 30 Oct 2026)

- **Part A** is the contract generated on the silver Mac (`pipeline/make_data_contract.py`, package of 30 Oct), copied verbatim from `docs/silver/2026-10-30/docs/data-contract.md`. **It is authoritative** for table names, columns, types and value formats. The test fixture generator, the importer and the engine follow it.
- **Part B** holds the app-side rules: how the app reads the tables, replay safety, validation, and the tables still missing.
- Earlier versions are in `docs/silver/2026-10-29/` and `archive/docs/`.

---

# Part A — generated on the silver Mac (verbatim)

Generated on the silver Mac by pipeline/make_data_contract.py. Formats use A = letter, 9 = digit. Source data are all text; types below are as stored in the analytics/derived tables. Compare codes with upper(trim()). Use this to build the synthetic generator and the importer.

## delay_events
one row per delay event (line- or order-level) with its PO line. Rows: 816.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| email_id | VARCHAR | 100% | 428 | format: `99999` (697), `9999` (110), `999` (9) |
| line_no | INTEGER | 100% | 20 | min 1, max 20 |
| sent_date | DATE | 100% | 253 | min 2024-01-09, max 2025-12-17 |
| event_type | VARCHAR | 100% | 7 | values: shipping_notice (216), order_confirmation (206), new_delivery_date (188), partial_delivery (85), delay_notice (69), anticipation (29), solicitation (23) |
| selection_reason | VARCHAR | 100% | 3 | values: change_of_plan (673), v1_quoted_history (84), error_pattern (59) |
| sender_role | VARCHAR | 100% | 3 | values: supplier (788), forwarder (27), internal (1) |
| reason_category | VARCHAR | 100% | 4 | values: none (679), production_capacity (115), logistics (16), holidays_closure (6) |
| affects_delivery | BOOLEAN | 100% | 2 | values: True (488), False (328) |
| supplier_tag | VARCHAR | 100% | 77 | format: `9999` (815) |
| order_number_raw | VARCHAR | 99% | 310 | format: `9999` (306), `AAAA` (132), `99/99999` (123) |
| order_number | VARCHAR | 83% | 309 | format: `9999` (306), `99/99999` (123), `A999999A` (59) |
| order_n | INTEGER | 70% | 215 | min 1, max 9055 |
| order_years | VARCHAR | 70% | 13 | format: `9999,9999` (370), `9999` (201); 13 distinct values |
| item | VARCHAR | 74% | 329 | format: `A999999A` (520), `A999999A999` (43), `999999A` (29) |
| supplier_item_code | VARCHAR | 27% | 68 | format: `AAAA` (120), `9999999999AA99` (27), `999999` (14) |
| quantity | DOUBLE | 58% | 180 | min 1.0, max 2000000.0 |
| unit | VARCHAR | 56% | 20 | format: `AA` (347), `AAAAA` (53), `AAA` (48); 20 distinct values |
| qty_status | VARCHAR | 100% | 3 | values: in_text (399), none (344), not_in_text (73) |
| old_date | DATE | 30% | 102 | min 2024-01-01, max 2025-12-23 |
| new_date_model | DATE | 100% | 312 | min 2024-01-10, max 2026-02-09 |
| new_date | DATE | 100% | 311 | min 2024-01-09, max 2026-02-09 |
| date_status | VARCHAR | 100% | 3 | values: explicit (575), relative_ok (214), relative_recomputed (27) |
| new_date_weekend | BOOLEAN | 100% | 2 | values: False (800), True (16) |
| date_kind | VARCHAR | 100% | 3 | values: arrival (529), ship (283), unknown (4) |
| qty_now | DOUBLE | 6% | 38 | min 0.0, max 7000.0 |
| date_now | DATE | 7% | 30 | min 2024-01-09, max 2026-01-10 |
| qty_later | DOUBLE | 6% | 35 | min 0.0, max 6000.0 |
| date_later | DATE | 9% | 36 | min 2024-01-11, max 2026-01-30 |
| split_status | VARCHAR | 100% | 4 | values: none (701), split (55), copy_removed (33), partial_fields (27) |
| item_raw | VARCHAR | 74% | 331 | format: `A999999A` (516), `A999999A999` (40), `999999A` (29) |
| item_fix | VARCHAR | 1% | 2 | format: `AAAAAAAA_AAAA_AAA` (5), `AAAAAA_AAAAAAAAA` (3) |
| event_scope | VARCHAR | 100% | 2 | values: line (593), order (223) |
| a | VARCHAR | 100% | 2 | format: `9999` (816) |
| s | VARCHAR | 1% | 2 | format: `` (806), `A` (10) |
| n | VARCHAR | 100% | 421 | format: `9999` (673), `999` (129), `99` (13) |
| r | VARCHAR | 100% | 83 | format: `99` (445), `9` (336), `999` (35) |
| po_supplier | VARCHAR | 100% | 85 | format: `99999999` (816) |
| po_qty | DOUBLE | 100% | 191 | min 1.0, max 20000.0 |
| d_order | DATE | 100% | 257 | min 2024-01-02, max 2025-12-12 |
| d_original | DATE | 100% | 305 | min 2024-01-08, max 2026-03-30 |
| d_received | DATE | 96% | 300 | min 2024-01-15, max 2025-12-22 |
| n_candidates | BIGINT | 100% | 9 | min 1, max 19 |
| po_after_email | BOOLEAN | 100% | 2 | values: False (799), True (17) |
| match_level | VARCHAR | 100% | 11 | values: rule_link (286), order_level_rule (162), llm_order+rule_link (142), order_level_llm (61), supplier_item_qty (40), supplier_item_multi (37), llm_order (33), item_main_supplier_unique (22), thread_link (21), supplier_item_unique (11), item_any_supplier_unique (1) |
| match_confidence | VARCHAR | 100% | 2 | values: high (522), medium (294) |
| slip_days_vs_original | BIGINT | 100% | 130 | min -217, max 162 |
| actual_minus_new_date | BIGINT | 96% | 93 | min -70, max 134 |
| qty_above_po | BOOLEAN | 100% | 2 | values: False (698), True (118) |
| qty_scope | VARCHAR | 100% | 8 | values: line (256), order_line (223), none (171), not_in_text (68), mismatch (57), number_format_fix (24), po_item_total (14), open_total (3) |
| qty_used | DOUBLE | 100% | 206 | min 1.0, max 20000.0 |

## po_lines
purchase order lines (key a, s, n, r). Rows: 92,600.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| order_code | VARCHAR | 100% | 91,157 | format: `A999999999999 /99` (57236), `A999999999999 /9` (29965), `A999999999999 /999` (5399) |
| a | VARCHAR | 100% | 2 | format: `9999` (92600) |
| s | VARCHAR | 4% | 2 | format: `` (88942), `A` (3658) |
| n | VARCHAR | 100% | 9,567 | format: `9999` (78737), `999` (11738), `99` (1980) |
| r | VARCHAR | 100% | 309 | format: `99` (57236), `9` (29965), `999` (5399) |
| supplier | VARCHAR | 100% | 516 | format: `99999999` (92594), `9999999` (6) |
| supplier_group | VARCHAR | 100% | 5 | format: `9999` (92600) |
| item | VARCHAR | 100% | 7,119 | format: `A999999A` (56917), `A` (13715), `A999999A999` (5508) |
| warehouse | VARCHAR | 100% | 11 | format: `9` (80302), `99` (8083), `9999` (4215) |
| qty | DOUBLE | 100% | 1,598 | min 0.0, max 126000.0 |
| price | DOUBLE | 100% | 6,665 | min -23070.0, max 460000.0 |
| line_value | DOUBLE | 100% | 17,998 | min -23070.0, max 496000.0 |
| closed_flag | VARCHAR | 100% | 2 | values: S (91358), C (1242) |
| d_order | DATE | 100% | 540 | min 2024-01-02, max 2025-12-30 |
| d_original | DATE | 100% | 787 | min 2022-11-02, max 2029-09-01 |
| d_due | DATE | 100% | 801 | min 2021-01-15, max 2027-02-15 |
| d_first_receipt | DATE | 93% | 489 | min 2024-01-08, max 2025-12-31 |
| d_received | DATE | 93% | 490 | min 2024-01-08, max 2025-12-31 |
| n_receipts | HUGEINT | 93% | 12 | min 1, max 13 |
| qty_received | DOUBLE | 93% | 1,630 | min 0.0, max 126000.0 |
| lt_planned_days | BIGINT | 100% | 462 | min -508, max 1499 |
| lt_actual_days | BIGINT | 93% | 267 | min -40, max 584 |
| days_late_vs_original | BIGINT | 93% | 379 | min -1451, max 537 |
| days_late_vs_due | BIGINT | 93% | 291 | min -430, max 1473 |
| received | BOOLEAN | 100% | 2 | values: True (85960), False (6640) |
| late_vs_original | BOOLEAN | 93% | 2 | values: False (63038), True (22922), None (6640) |
| late_vs_due | BOOLEAN | 93% | 2 | values: False (76452), True (9508), None (6640) |
| date_changed | BOOLEAN | 100% | 2 | values: False (61461), True (31139) |
| date_pushed_out | BOOLEAN | 100% | 2 | values: False (63950), True (28650) |
| days_moved | BIGINT | 100% | 413 | min -1461, max 965 |
| partial_delivery | BOOLEAN | 100% | 2 | values: False (83035), True (9565) |
| short_quantity | BOOLEAN | 93% | 2 | values: False (84374), None (6640), True (1586) |

## supply_demand_links.links
engine INPUT built on the silver Mac: one row per delay event x demand (as of the email date); t_* = truth. Rows: 100,076.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| event_id | BIGINT | 100% | 776 | min 1, max 816 |
| as_of | DATE | 100% | 245 | min 2024-01-09, max 2025-12-17 |
| delayed_item | VARCHAR | 100% | 387 | format: `A999999A` (82149), `999999A` (14808), `A999999A999` (2209) |
| level | INTEGER | 100% | 6 | min 1, max 6 |
| need_item | VARCHAR | 100% | 424 | format: `A999999A` (81318), `999999A` (14670), `A999999A999` (3118) |
| demand_source | VARCHAR | 100% | 2 | values: as_built (66656), bom (33420) |
| pa | VARCHAR | 67% | 2 | values: 2024 (45798), None (33420), 2025 (20858) |
| ps | VARCHAR | 0% | 2 | values:  (66368), None (33420), T (288) |
| pn | VARCHAR | 67% | 18,107 | format: `99999` (38923), `9999` (25275), `999` (2130) |
| pr | VARCHAR | 67% | 6 | values: 1 (64948), None (33420), 5 (1620), 10 (54), 6 (27), 65 (6), 20 (1) |
| prod_code | VARCHAR | 67% | 20,862 | format: `A999999999999 /9` (64216), `A999999999999 /99` (2386), `A999999999999 /999` (54) |
| prod_item | VARCHAR | 67% | 3,346 | format: `AAAA99AA9AA-9A9A` (18524), `AAAA99AA9AA-9A99` (12072), `AAAA99AA9AA` (8866) |
| prod_qty | DOUBLE | 67% | 257 | min 1.0, max 17470.0 |
| p_order | DATE | 67% | 458 | min 2024-01-03, max 2025-12-15 |
| d_plan_start | DATE | 67% | 458 | min 2024-01-03, max 2025-12-15 |
| d_plan_end | DATE | 67% | 534 | min 2024-01-14, max 2026-03-27 |
| subcontracted | BOOLEAN | 67% | 2 | values: False (66368), None (33420), True (288) |
| qty_needed | DOUBLE | 100% | 473 | min 0.0, max 3200.0 |
| need_date | DATE | 100% | 803 | min 2023-12-26, max 2026-05-11 |
| need_date_final | DATE | 67% | 643 | min 2024-01-14, max 2026-03-05 |
| partly_issued | BOOLEAN | 67% | 2 | values: False (66374), None (33420), True (282) |
| path | VARCHAR | 2% | 50 | format: `A999999A999` (909), `A999999A` (774), `999999A999` (12) |
| ca | VARCHAR | 98% | 4 | values: 2024 (62539), 2025 (33467), 2023 (2492), None (1574), 2022 (4) |
| cn | VARCHAR | 98% | 9,309 | format: `9999` (57752), `99999` (30476), `999` (7805) |
| cr | VARCHAR | 98% | 171 | format: `99` (64760), `9` (30389), `999` (3353) |
| customer | VARCHAR | 96% | 972 | format: `9999999` (95924) |
| customer_item | VARCHAR | 96% | 3,571 | format: `AAAA99AA9AA-9A9A` (22072), `A9AA99AA9AA` (20977), `AAAA99AA9AA-9A99` (14640) |
| customer_qty | DOUBLE | 96% | 206 | min 0.0, max 1200.0 |
| d_requested | DATE | 96% | 564 | min 2024-01-15, max 2026-11-18 |
| d_confirmed | DATE | 95% | 603 | min 2024-01-17, max 2027-02-10 |
| customer_due | DATE | 96% | 661 | min 2024-01-02, max 2026-05-11 |
| customer_link_source | VARCHAR | 100% | 5 | format: `AAA` (71006), `AA_AAAAA` (27426), `AAAA` (1574) |
| mrp_agrees_as_built | BOOLEAN | 67% | 2 | values: True (37469), None (33420), False (29187) |
| both_links | BOOLEAN | 67% | 2 | values: True (37469), None (33420), False (29187) |
| confidence | VARCHAR | 100% | 3 | values: high (36391), low (35064), medium (28621) |
| t_prod_completed | DATE | 66% | 477 | min 2024-01-11, max 2025-12-19 |
| t_customer_shipped | DATE | 91% | 471 | min 2024-01-12, max 2025-12-23 |
| need_before_new_date | BOOLEAN | 100% | 2 | values: False (55825), True (44251) |

## impact_v0.impact_links
reference engine OUTPUT per event x demand (stock unknown = 0). Rows: 100,076.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| event_id | BIGINT | 100% | 776 | min 1, max 816 |
| as_of | TIMESTAMP | 100% | 245 | min 2024-01-09 00:00:00, max 2025-12-17 00:00:00 |
| level | INTEGER | 100% | 6 | min 1, max 6 |
| need_item | VARCHAR | 100% | 424 | format: `A999999A` (81318), `999999A` (14670), `A999999A999` (3118) |
| demand_source | VARCHAR | 100% | 2 | values: as_built (66656), bom (33420) |
| pa | VARCHAR | 67% | 2 | values: 2024 (45798), None (33420), 2025 (20858) |
| ps | VARCHAR | 0% | 2 | values:  (66368), None (33420), T (288) |
| pn | VARCHAR | 67% | 18,107 | format: `99999` (38923), `9999` (25275), `999` (2130) |
| pr | VARCHAR | 67% | 6 | values: 1 (64948), None (33420), 5 (1620), 10 (54), 6 (27), 65 (6), 20 (1) |
| prod_code | VARCHAR | 67% | 20,862 | format: `A999999999999 /9` (64216), `A999999999999 /99` (2386), `A999999999999 /999` (54) |
| prod_item | VARCHAR | 67% | 3,346 | format: `AAAA99AA9AA-9A9A` (18524), `AAAA99AA9AA-9A99` (12072), `AAAA99AA9AA` (8866) |
| qty_needed | DOUBLE | 100% | 473 | min 0.0, max 3200.0 |
| need_date | TIMESTAMP | 100% | 803 | min 2023-12-26 00:00:00, max 2026-05-11 00:00:00 |
| cover_base | TIMESTAMP_NS | 71% | 376 |  |
| cover_new | TIMESTAMP_NS | 72% | 439 |  |
| delay_days | BIGINT | 100% | 63 | min 0, max 147 |
| d_plan_start | TIMESTAMP | 67% | 458 | min 2024-01-03 00:00:00, max 2025-12-15 00:00:00 |
| d_plan_end | TIMESTAMP | 67% | 534 | min 2024-01-14 00:00:00, max 2026-03-27 00:00:00 |
| new_completion | TIMESTAMP_NS | 67% | 601 |  |
| ca | VARCHAR | 98% | 4 | values: 2024 (62539), 2025 (33467), 2023 (2492), None (1574), 2022 (4) |
| cn | VARCHAR | 98% | 9,309 | format: `9999` (57752), `99999` (30476), `999` (7805) |
| cr | VARCHAR | 98% | 171 | format: `99` (64760), `9` (30389), `999` (3353) |
| customer | VARCHAR | 96% | 972 | format: `9999999` (95924) |
| customer_due | TIMESTAMP | 96% | 661 | min 2024-01-02 00:00:00, max 2026-05-11 00:00:00 |
| customer_link_source | VARCHAR | 100% | 5 | format: `AAA` (71006), `AA_AAAAA` (27426), `AAAA` (1574) |
| customer_slack | DOUBLE | 96% | 190 | min -496.0, max 194.0 |
| hit | BOOLEAN | 100% | 2 | values: False (89428), True (10648) |
| confidence | VARCHAR | 100% | 3 | values: high (36391), low (35064), medium (28621) |
| t_prod_completed | TIMESTAMP | 66% | 477 | min 2024-01-11 00:00:00, max 2025-12-19 00:00:00 |
| t_customer_shipped | TIMESTAMP | 91% | 471 | min 2024-01-12 00:00:00, max 2025-12-23 00:00:00 |

## impact_v0.impact_events
reference engine OUTPUT per event: KPIs, proposal, priority. Rows: 816.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| event_id | BIGINT | 100% | 816 | min 1, max 816 |
| as_of | TIMESTAMP_NS | 100% | 253 |  |
| item | VARCHAR | 99% | 408 | format: `A999999A` (686), `999999A` (58), `A999999A999` (45) |
| demands | BIGINT | 100% | 220 | min 0, max 1183 |
| demands_hit | BIGINT | 100% | 94 | min 0, max 727 |
| prod_orders_hit | BIGINT | 100% | 61 | min 0, max 584 |
| customer_lines_hit | BIGINT | 100% | 80 | min 0, max 589 |
| customers_hit | BIGINT | 100% | 57 | min 0, max 162 |
| short_qty | DOUBLE | 100% | 224 | min 0.0, max 8164.0 |
| worst_slack | DOUBLE | 36% | 68 | min -368.0, max -1.0 |
| earliest_due_hit | TIMESTAMP_NS | 36% | 162 |  |
| max_delay_days | BIGINT | 100% | 44 | min 0, max 147 |
| proposal | VARCHAR | 100% | 4 | values: accept (502), ask_partial (228), chase_and_reconfirm_customers (65), chase (21) |
| reason | VARCHAR | 100% | 243 | format: `AAAAA-AAAAAAAAAAA AAAAA: AAAAA AAAAAA AAAAAA AAAAA AAAA AAAAAA AAA AAA AAAA.` (462), `99 AAAAA AAAAAA AAA AAA AAAA; A AAAAAAA AAAAAAAA AA 999 AA 9999-99-99 AAAAA AAAAAAA AAAA.` (69), `9 AAAAA AAAAAA AAA AAA AAAA; A AAAAAAA AAAAAAAA AA 99 AA 9999-99-99 AAAAA AAAAAAA AAAA.` (45) |
| partial_qty | DOUBLE | 38% | 223 | min 1.0, max 8164.0 |
| partial_by | TIMESTAMP_NS | 38% | 174 |  |
| priority | DOUBLE | 100% | 198 | min 0.0, max 33117.0 |

## production_orders
production order lines (key a, s, n, r). Rows: 92,771.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| order_code | VARCHAR | 100% | 92,668 | format: `A999999999999 /9` (86358), `A999999999999 /99` (4991), `A999999999999 /999` (1422) |
| a | VARCHAR | 100% | 2 | format: `9999` (92771) |
| s | VARCHAR | 6% | 3 | format: `` (87101), `A` (5670) |
| n | VARCHAR | 100% | 44,112 | format: `99999` (67228), `9999` (17885), `999` (6267) |
| r | VARCHAR | 100% | 127 | format: `9` (86358), `99` (4991), `999` (1422) |
| account | VARCHAR | 100% | 23 | format: `99999999` (92771); 23 distinct values |
| subcontracted | BOOLEAN | 100% | 2 | values: False (87101), True (5670) |
| item | VARCHAR | 100% | 7,792 | format: `AA9999AA` (15162), `A99999AA` (11003), `AA999999A` (10748) |
| warehouse | VARCHAR | 100% | 6 | format: `9` (92516), `99` (252), `9999` (3) |
| qty | DOUBLE | 100% | 494 | min 0.0, max 9999.0 |
| closed_flag | VARCHAR | 100% | 2 | values: S (92750), C (21) |
| d_order | DATE | 100% | 505 | min 2024-01-03, max 2025-12-30 |
| d_plan_start | DATE | 100% | 505 | min 2024-01-03, max 2025-12-30 |
| d_plan_end | DATE | 100% | 505 | min 2024-01-03, max 2025-12-30 |
| d_original | DATE | 100% | 677 | min 2023-03-08, max 2026-12-31 |
| d_due | DATE | 100% | 694 | min 2023-03-08, max 2090-01-01 |
| d_first_receipt | DATE | 97% | 499 | min 2024-01-09, max 2025-12-22 |
| d_completed | DATE | 97% | 500 | min 2024-01-09, max 2025-12-23 |
| qty_produced | DOUBLE | 97% | 540 | min 0.0, max 6000.0 |
| days_late_vs_original | BIGINT | 97% | 300 | min -378, max 408 |
| days_late_vs_due | BIGINT | 97% | 216 | min -389, max 392 |
| late_vs_original | BOOLEAN | 97% | 2 | values: False (79244), True (10982), None (2545) |
| date_changed | BOOLEAN | 100% | 2 | values: False (65299), True (27472) |

## production_components
as-built component demand per production order line. Rows: 4,309,920.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| a | VARCHAR | 100% | 2 | format: `9999` (4309920) |
| s | VARCHAR | 0% | 3 | format: `` (4302681), `A` (7239) |
| n | VARCHAR | 100% | 44,111 | format: `99999` (3297430), `9999` (918340), `999` (82510) |
| r | VARCHAR | 100% | 21,094 | format: `999` (2852211), `99` (785777), `9999` (496415) |
| production_order | VARCHAR | 100% | 83,691 | format: `A999999999999` (4309920) |
| component | VARCHAR | 100% | 6,773 | format: `A999999A` (2531588), `999999A` (849707), `999999A9` (366927) |
| qty_required | DOUBLE | 100% | 1,397 | min 0.0, max 6300.0 |
| d_needed | DATE | 100% | 818 | min 2023-01-25, max 2026-12-25 |
| d_first_issue | DATE | 97% | 499 | min 2024-01-09, max 2025-12-22 |
| d_issued | DATE | 97% | 500 | min 2024-01-09, max 2025-12-23 |
| qty_issued | DOUBLE | 97% | 2,059 | min 0.0, max 6300.0 |
| days_issue_vs_needed | BIGINT | 97% | 240 | min -373, max 434 |

## customer_lines
customer order lines (key a, s, n, r). Rows: 130,817.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| order_code | VARCHAR | 100% | 130,817 | format: `A999999999999 /99` (90791), `A999999999999 /9` (34245), `A999999999999 /999` (5781) |
| a | VARCHAR | 100% | 2 | format: `9999` (130817) |
| s | VARCHAR | 0% | 1 | format: `` (130817) |
| n | VARCHAR | 100% | 17,824 | format: `9999` (67513), `99999` (55712), `999` (6691) |
| r | VARCHAR | 100% | 311 | format: `99` (90791), `9` (34245), `999` (5781) |
| customer | VARCHAR | 100% | 1,479 | format: `9999999` (130817) |
| item | VARCHAR | 100% | 9,155 | format: `AA9999AA` (16735), `AA999999A` (11881), `A99999AA` (11346) |
| warehouse | VARCHAR | 100% | 9 | format: `9` (125368), `99` (5444), `9999` (5) |
| qty | DOUBLE | 100% | 311 | min 0.0, max 11168.0 |
| price | DOUBLE | 100% | 4,609 | min -4003.0, max 24000.0 |
| line_value | DOUBLE | 100% | 11,004 | min -4003.0, max 1239000.0 |
| closed_flag | VARCHAR | 100% | 2 | values: S (130782), C (35) |
| d_order | DATE | 100% | 495 | min 2024-01-02, max 2025-12-31 |
| d_requested | DATE | 90% | 685 | min 2009-12-19, max 2027-03-29 |
| d_confirmed | DATE | 89% | 779 | min 2024-01-11, max 2027-03-29 |
| d_original | DATE | 100% | 799 | min 2023-07-03, max 2027-10-16 |
| d_due | DATE | 100% | 835 | min 2024-01-02, max 2027-03-29 |
| d_first_shipment | DATE | 84% | 487 | min 2024-01-10, max 2025-12-29 |
| d_shipped | DATE | 84% | 487 | min 2024-01-10, max 2025-12-29 |
| n_shipments | HUGEINT | 84% | 12 | min 1, max 15 |
| qty_shipped | DOUBLE | 84% | 279 | min 0.0, max 11168.0 |
| days_late_vs_requested | BIGINT | 83% | 301 | min -402, max 539 |
| days_late_vs_confirmed | BIGINT | 83% | 241 | min -388, max 513 |
| days_late_vs_original | BIGINT | 84% | 344 | min -1094, max 539 |
| days_late_vs_due | BIGINT | 84% | 246 | min -385, max 513 |
| confirmed_minus_requested | BIGINT | 88% | 284 | min -364, max 5849 |
| shipped | BOOLEAN | 100% | 2 | values: True (109607), False (21210) |
| late_vs_requested | BOOLEAN | 83% | 2 | values: False (76810), True (32281), None (21726) |
| late_vs_confirmed | BOOLEAN | 83% | 2 | values: False (96889), None (21791), True (12137) |
| date_changed | BOOLEAN | 100% | 2 | values: True (90081), False (40736) |
| date_pushed_out | BOOLEAN | 100% | 2 | values: True (80632), False (50185) |
| partial_delivery | BOOLEAN | 100% | 2 | values: False (128298), True (2519) |

## prod_to_customer
as-built link production order -> customer order line. Rows: 80,930.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| a | VARCHAR | 100% | 2 | format: `9999` (80930) |
| s | VARCHAR | 0% | 1 | format: `` (80930) |
| n | VARCHAR | 100% | 43,925 | format: `99999` (62704), `9999` (16430), `999` (1633) |
| r | VARCHAR | 100% | 1 | format: `9` (80930) |
| ic_type | VARCHAR | 100% | 1 | values: R (80930) |
| ic_a | VARCHAR | 100% | 5 | format: `9999` (80930) |
| ic_n | VARCHAR | 100% | 16,480 | format: `9999` (41874), `99999` (34097), `999` (4428) |
| ic_r | VARCHAR | 100% | 216 | format: `99` (54933), `9` (23061), `999` (2936) |

## supplier_item_leadtimes
measured lead times per supplier x item. Rows: 3,941.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| supplier | VARCHAR | 100% | 308 | format: `99999999` (3941) |
| item | VARCHAR | 100% | 3,551 | format: `A999999A` (2715), `A999999A999` (272), `A` (205) |
| received_lines | BIGINT | 100% | 174 | min 3, max 3993 |
| median_lt_planned | DOUBLE | 100% | 188 | min 0.0, max 211.5 |
| median_lt_actual | DOUBLE | 100% | 251 | min 0.0, max 510.0 |
| p80_lt_actual | DOUBLE | 100% | 1,093 | min 0.0, max 510.0 |
| lt_gap_days | DOUBLE | 100% | 196 | min -75.5, max 426.0 |
| pct_late | DOUBLE | 100% | 414 | min 0.0, max 100.0 |

## mrp_pegging (Cyberplan ORDER_NEW_HIS)
MRP-created production orders and the customer order line they serve (all text in the source). Rows: 63,380.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| ID | VARCHAR | 100% | 63,380 | format: `99999` (53389), `9999` (8993), `999` (899) |
| ERPDOC | VARCHAR | 99% | 61,720 | format: `A999999999999` (60625), `A999999999999A` (1274), `A999999999999 ` (1038) |
| CORDER | VARCHAR | 96% | 60,616 | format: `A999999999999 /99` (41721), `A999999999999 /9` (17227), `AAAA` (2312) |
| ITEM_CODE | VARCHAR | 100% | 6,518 | format: `AA9999AA` (11039), `AAAA99AA9AA-9A99` (8040), `A99999AA` (7999) |
| M_B | VARCHAR | 100% | 3 | values: M (62070), D (1280), X (30) |
| QTY | VARCHAR | 100% | 232 | format: `9.9999` (51119), `99.9999` (10250), `999.9999` (1915) |
| STDATE | VARCHAR | 100% | 3,930 | format: `9999-99-99 99:99:99.999` (63380) |
| DUEDATE | VARCHAR | 100% | 1,585 | format: `9999-99-99 99:99:99.999` (63380) |
| EXPDATE | VARCHAR | 100% | 366 | format: `9999-99-99 99:99:99.999` (63380) |

## mrp_moves (Cyberplan ORDER_MOD_HIS)
MRP move/postpone messages on production orders. Rows: 5,084.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| ID | VARCHAR | 100% | 5,084 | format: `9999` (4186), `999` (788), `99` (88) |
| CODE | VARCHAR | 100% | 4,750 | format: `A999999999999 /9` (4704), `A999999999999 /99` (377), `A999999999999 /999` (3) |
| CORDER | VARCHAR | 95% | 3,950 | format: `A999999999999 /99` (3249), `A999999999999 /9` (1371), `AAAA` (267) |
| ITEM_CODE | VARCHAR | 100% | 1,540 | format: `AAAA99AA9AA` (1245), `A9AA99AA9AA` (771), `AAAA99AA9AA-9A99` (651) |
| QTY | VARCHAR | 100% | 81 | format: `9.9999` (2761), `99.9999` (2180), `999.9999` (143) |
| STDATE | VARCHAR | 100% | 772 | format: `9999-99-99 99:99:99.999` (5084) |
| DUEDATE | VARCHAR | 100% | 379 | format: `9999-99-99 99:99:99.999` (5084) |
| EXPDATE | VARCHAR | 100% | 217 | format: `9999-99-99 99:99:99.999` (5084) |

## item_master (artico, subset)
items; ar_coddb -> BOM. Rows: 88,906.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| ar_codart | VARCHAR | 100% | 88,906 | format: `A999999A` (30803), `A999999999` (8349), `AA999999A` (4834) |
| ar_coddb | VARCHAR | 42% | 36,962 | format: `AAAA` (50873), `A999999999` (8181), `AAAA99AA9AA-9A9A` (3926) |
| ar_tipo | VARCHAR | 82% | 5 | values: 0 (70686), NULL (16355), 4 (1557), 2 (204), 1 (104) |
| ar_makebuy | VARCHAR | 100% | 3 | values: M (31400),   (31122), B (26384) |
| ar_forn | VARCHAR | 100% | 436 | format: `99999999` (66896), `9` (22010) |
| ar_forn2 | VARCHAR | 100% | 98 | format: `9` (87582), `99999999` (1324) |
| ar_codappr | VARCHAR | 100% | 7 | values: 0 (58589), 128 (16452), 154 (9486), 145 (3155), 329 (1192), 323 (30), 153 (2) |
| ar_unmis | VARCHAR | 100% | 11 | values: NR (60739), PZ (27634), MT (171),   (170), . (99), KG (45), ML (22), MQ (21), CF (3), SC (1), MC (1) |

## bom_header (distbas)
BOM headers. Rows: 36,639.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| db_coddb | VARCHAR | 100% | 36,639 | format: `A999999999` (8065), `AAAA99AA9AA-9A9A` (3920), `AA999999A` (3341) |
| db_fantasma | VARCHAR | 100% | 2 | values: S (33287), N (3352) |
| db_verscorr | VARCHAR | 100% | 1 | values: 000 (36639) |

## bom_line (movdis, subset)
BOM lines parent BOM -> child item, with validity. Rows: 188,153. Key `(md_coddb, md_codfigli, md_dtinval, md_riga)`.

| column | type | filled | distinct | values / format |
|---|---|---|---|---|
| md_coddb | VARCHAR | 100% | 36,640 | format: `A999999999` (36407), `AAAA99AA9AA` (20097), `AAAA99AA9AA-9A9A` (15010) |
| md_riga | VARCHAR | 100% | — | BOM line number; in the key since 31 Oct (#20): the same child can appear twice in one BOM with the same validity (110 groups in the real data) |
| md_codfigli | VARCHAR | 100% | 21,545 | format: `A999999A` (71879), `999999A` (15524), `A99999` (10488) |
| md_quant | VARCHAR | 100% | 139 | format: `9.999999999` (186948), `99.999999999` (1194), `999.999999999` (8) |
| md_unmis | VARCHAR | 100% | 8 | values: NR (140154), PZ (47131), MT (592), KG (222), ML (43), MQ (8),   (2), CF (1) |
| md_sfrido | VARCHAR | 100% | 1 | values: 0.000000000 (188153) |
| md_dtinval | VARCHAR | 100% | 1,262 | format: `9999-99-99 99:99:99.999` (188153) |
| md_dtfival | VARCHAR | 100% | 410 | format: `9999-99-99 99:99:99.999` (188153) |
| md_ritardo | VARCHAR | 100% | 1 | values: 0 (188153) |

## Relationship statistics (for the synthetic generator)

| relationship | value |
|---|---|
| components per production order line (p50 / p90 / max) | 1.0, 1.0, 1 |
| production order lines that need the same item in the same month (fan-out per item-month, p50 / p90 / max) | 5.0, 72.0, 3854 |
| customer lines per production order (as-built, p50 / p90 / max) | 1.0, 1.0, 1 |
| open PO lines per supplier x item at the same time (approx: lines per supplier x item x month, p50 / p90 / max) | 1.0, 4.0, 267 |
| BOM lines per BOM (p50 / p90 / max) | 3.0, 9.0, 147 |
| items sharing one BOM code (BOM codes used by > 1 item) | 195 |
| PO lines per delay event email (p50 / p90 / max) | 1.0, 3.0, 20 |
| PO line lead time d_original - d_order, days (p10 / p50 / p90) | 0.0, 13.0, 37.0 |
| delay slip new_date - d_original in delay_events, days (p10 / p50 / p90) | -14.0, 4.0, 41.5 |
| production order planned duration d_plan_end - d_plan_start, days (p10 / p50 / p90) | 0.0, 0.0, 0.0 |

Keys and links: delay_events (a, s, n, r) -> po_lines; po_lines.item = production_components.component (demand, need date d_needed); production_components (a, s, n, r) -> production_orders; production_orders (a, s, n, r) -> prod_to_customer (ic_a, ic_n, ic_r) -> customer_lines; Cyberplan pegging: left(ERPDOC, 13) = production order 'H' + year + 8 digits, CORDER = customer order line code 'R... /line'. Item -> BOM: artico.ar_coddb -> movdis.md_coddb (valid md_dtinval <= date < md_dtfival); explode through BOMs whose distbas.db_fantasma = 'S', stop at 'N'.

---

# Part B — app-side rules

## B1. Package and import
- **Files.** Silver exports the Part A tables as Parquet under `$DATA_DIR/contract/<table>.parquet`, with a `MANIFEST.json` that holds:
  - `contract_version`
  - `export_date`
  - `synthetic`: true or false
  - `row_counts`

  The live package says `false`. The test fixture generator writes the same package with `synthetic: true`.
- **Validation.** The importer checks the whole package before it writes anything, and refuses it if:
  - a required table or column is missing
  - a type is wrong
  - a key is duplicated
  - an enum value is unknown
  - a row count differs from the manifest
- **Codes.**
  - Compare codes with `upper(trim())`.
  - Keys are VARCHAR. `s` is often `''`.
  - The customer account has 7 digits; the supplier account has 8.
  - `order_code` is display-only.
- **Prices.** `price` is never needed by the engine. `line_value` of `po_lines` and `customer_lines` is read only for the value of the delay (post-parity, B11), never by the reference engine; the Postgres importer drops both.
- **Component → production order link (to confirm with silver).** Part A says `production_components (a, s, n, r) -> production_orders`. But the component `r` takes thousands of values, while the production-order `r` is mostly 1 digit. Phase 1 on the real data found the working join is the header: `(a, s, n)`, or `production_order` = `left(order_code, 13)`. The app joins on `(a, s, n)` and reports orphan links as warnings.
- **Cyberplan text fields.** `QTY` and the dates (`STDATE`, `DUEDATE`, `EXPDATE`) are text and are parsed on import. `left(ERPDOC, 13)` is the production-order code.
- **Duplicate BOM lines.** `bom_line` may hold the same child twice in one BOM with the same validity (different `md_riga`, often a different quantity). The engine reads every row, as the reference does; the where-used keeps the largest quantity per top item. Never deduplicate on import.
- **Links outside the package.** `prod_to_customer` may point to a customer line that is not in `customer_lines` (customer orders before the export window, or lines missing from their order; 0.9 % of the real links, #8). Keep the link: the production order is a demand, the customer fields stay null and the line is never counted as late. The reader reports it as a warning, never an error.

## B2. Replay rules (what the app may read as of a date)
| Table | Known when |
|---|---|
| po_lines | row: `d_order ≤ as_of`; received: `d_received ≤ as_of`. Never use `d_due`, `date_changed`, `date_pushed_out`, `days_moved`, `late_*` or `days_late_*` |
| delay_events | `sent_date ≤ as_of`. `actual_minus_new_date`, `d_received` and `slip_days_vs_original` are for the backtest only |
| production_orders | `d_order ≤ as_of`; completed: `d_completed ≤ as_of`. Never use `d_due`, `date_changed` or `late_*` |
| production_components | with its production order; issued: `d_issued ≤ as_of` |
| customer_lines | `d_order ≤ as_of`; shipped: `d_shipped ≤ as_of`. `d_confirmed` is end state: treat it as known from `d_order` (assumption; no confirmation date in the export) |
| prod_to_customer (as_built) | from the later of the two orders' `d_order` |
| mrp_pegging / mrp_moves | `EXPDATE ≤ as_of` |
| supplier_item_leadtimes | computed over all history, so **not replay-safe**. For the backtest, silver should export an as_of version, or the app recomputes it from po_lines received before as_of |
| BOM (item_master / bom_header / bom_line) | lines valid when `md_dtinval ≤ date < md_dtfival` |

## B3. Facts from the relationship statistics that shape the engine and the generator
- **Stable dates only (handoff 30 Oct §2).** Component need dates, production launch dates and customer confirmed/due dates are FINAL values in the export: they move with the order.
  - The engine uses only stable dates:
    - production order planned completion = `d_original` (the Cyberplan due date at creation)
    - **need date = planned completion − 1 day**
    - customer due = `d_original`, else requested
  - PO line: `d_original` is stable; the current date (`d_due`) is final and never an input.
  - The test fixture generator writes both a planned and a final date, so a test catches any use of the final one.
  - (Replaces the 29 Oct decision "planned start = earliest component `d_needed`".)
- **Single-valued links.** One component per production-order component line, and one customer line per production order (as-built). Fan-out happens per item: production orders needing the same item in the same month, p50 5, p90 72.
- **Delay events.**
  - 1 PO line per email at p50, 3.5 at p90.
  - Slip `new_date − d_original`: p10 −13 d, p50 +4 d, p90 +42 d.
  - `event_scope` is `line` or `order`; order-level events cover all open lines of the order.
  - `match_confidence` is only `high` or `medium` in delay_events (low is dropped upstream).
- **Quantities.** Use `qty_used` (≤ the PO line qty), not `quantity`. Splits are valid only when `split_status = 'split'`.

- **Fan-out and attribution.** A common part can feed hundreds of production orders (p90 ~230 per event). The engine allocates by need date and attributes only the **extra** shortage caused by the delay, compared with a baseline where the delayed line arrives on time.
- **Customer link priority.**
  1. Cyberplan pegging exported on or before as_of
  2. as-built link
  3. BOM, for orders not yet released (phantom S = explode through, N = issued as an item)

## B4. Engine input and reference output (new in silver's 30 Oct contract)
- `supply_demand_links.links` (engine **input**, one row per event × demand)
- `impact_v0.impact_links` and `impact_v0.impact_events` (reference engine **output**)

**The app's engine reads and writes exactly these shapes.**
- Columns `t_*` are truth, for the backtest only; the engine never reads them.
- Silver's proposal value is `chase_and_reconfirm_customers`. In the UI it is shortened to "chase + reconfirm"; the stored value stays as silver's.

## B5. Tables the engine needs that silver does not export yet
| Table | Status | Until then |
|---|---|---|
| stock_projection (snapshot_on, item, warehouse, day, on_hand, safety_stock) | **reconstructed for 2025 on silver (20 Nov 2026, #1), see B15**; a current-stock view for live use is not exported yet (#55) | optional table, read with `STOCK_MODE=on` (the default since 27 Nov 2026; optional `source` column, B15, for rows backfilled before the anchor): absent, too old or not usable for the event = **stock unknown**, free stock = 0, the reason in `impact_events.stock_note` |
| risk_scores (as_of, a, s, n, r, scored_by, p_late, expected_slip_days, top_reasons, model_version) | **shape agreed (31 Oct, columns `scored_by` / `model_version` added 2 Nov, #3), see B6**; risk model v2 built on silver (1 Nov, PR-AUC 0.674); fixture scores in the test fixture generator; silver's export in the contract format pending | optional table: absent = email delays only |
| ship-to-arrival days | reference engine uses ship date + 3 days | constant 3 days, as the reference |
| T terms per product family (arrival → production end, production end → shipment) | **shape agreed 3 Nov (#7), see B8**: T1 stays the engine rule (need = planned completion − 1 day), T2 per family in `time_terms`; family in `item_master.ar_famprod`; silver's export pending | optional: absent table or family = T2 of 0 (the reference slack) |
| supplier p80 re-slip as of a date (risk arrival mode) | inside build_impact_v0.py on silver | the app recomputes it from delay_events known before as_of |

## B6. risk_scores (agreed 31 Oct 2026, columns added 2 Nov, #3)
Silver's weekly supplier risk list (`docs/silver/2026-10-31/docs/plan-risk-through-chain-2026-10-31.md`): open PO lines are scored every Monday; the predicted-late lines go through the same impact chain as announced delays (#11, after parity). File `contract/risk_scores.parquet`, key `(as_of, a, s, n, r, scored_by)` (the same line and week is scored once per set), link `(a, s, n, r) -> po_lines`.

| column | type | rule | meaning |
|---|---|---|---|
| as_of | DATE | key | scoring date (a Monday on silver). The score is known from that day on: a view as of `d` reads the latest `as_of <= d` within the set it reads |
| a, s, n, r | VARCHAR | key | PO line key, as in `po_lines` |
| scored_by | VARCHAR | key, required | the score set: `tuned_train_only` or `v2_final_in_sample` (below) |
| p_late | DOUBLE | required, in [0, 1] | probability the line is received more than 7 days after `d_original` |
| expected_slip_days | DOUBLE | | expected days late (null allowed) |
| top_reasons | VARCHAR | | up to three feature names, most important first, joined with `;` (null allowed) |
| model_version | VARCHAR | required | the model that produced the row (silver's export: `risk_v2_2026-11-01`; test fixtures: `risk_v2_synthetic`) |

- **Two sets (`scored_by`).** `tuned_train_only` is the **honest set**: the model tuned on training data only, scored on the weeks outside it (Apr–Dec 2025 on silver). It is what a replay may use without hindsight, so **the app reads it by default** (`ChainData.risk_scores(as_of, scored_by=HONEST_SET)`, setting `risk_scored_by`) for the 2025 replay and the demo. `v2_final_in_sample` is the final v2 model on every week, in sample: more rows, optimistic scores; for comparison only.
- **Real export (2 Nov).** Silver's risk model v2 (1 Nov) exports both sets with `model_version = 'risk_v2_2026-11-01'`: weekly snapshots on Mondays, about 1,800 open lines per week, mean `p_late` about 0.28, median `expected_slip_days` about 4. Honest-set quality on Apr–Dec 2025: PR-AUC 0.674, ROC-AUC 0.815, top-50 precision 73.8 %, days-late MAE 10.4 days. The predicted-late list is the top 50 per week (`risk_top_k`) or `p_late >= 0.6` (`risk_p_min`).
- **Optional until silver exports it; absent table = email delays only.**
- **Test fixture scores.** The generator scores every open PO line (`d_order <= monday`, not fully received on or before it) on every Monday from the first Monday on or after the start date to the export date: `p_late` = 0.10 + 0.55 × supplier late rate + 0.25 × (received > 7 days late, hindsight) + noise in ±0.08, clipped to [0.01, 0.99]; `expected_slip_days = round(p_late × 14, 1)`; `top_reasons` = three names drawn from a fixed vocabulary. The `v2_final_in_sample` set holds every Monday; the `tuned_train_only` set only the Mondays from 1 April of the start year on (the honest window), with the same draw plus its own noise in ±0.05 (seeded separately), so the two sets differ a little. `model_version = risk_v2_synthetic`. Each row has its own seeded rng, so the other tables are unchanged. One named case, `risk_predicted` (`truth/chain_cases.json`), is a line with no delay email, open at the anchor Monday and feeding a demand, forced to `p_late = 0.85` in both sets.

## B7. supplier_profile (app side, 3 Nov 2026, #12)
Optional reference data: the language each supplier writes in, so the supplier draft opens in it. Not dated (as-of agnostic: the same on every replay day). File `contract/supplier_profile.parquet`, key `(supplier)`, no link check (a profile row without PO lines is harmless).

| column | type | rule | meaning |
|---|---|---|---|
| supplier | VARCHAR | key | supplier account, 8 digits, as `po_lines.supplier` (compared with `upper(trim())`) |
| language | VARCHAR | required, one of `it`, `en`, `de`, `fr`, `es` | ISO 639-1, lower case |

- **Use.** `ChainData.supplier_language(account)`; `GET /ui/events/{key}/draft` returns it as `supplier_language`. The draft opens in the supplier's language if `it` or `en`, in English for another listed language, else (no table, no row) in the UI language. The engine never reads it.
- **Absent table or account = unknown.** A value outside the list fails the contract check (as every enum); a duplicated account too.
- **Silver must export it** (not yet): one row per supplier account with a known language. Candidate sources on the silver Mac, in order: a language or country field of the supplier registry if the ERP has one (Italy → `it`); else the most frequent language of the supplier's own emails (`sender_role = 'supplier'`, last 12 months, at least 3 emails; a language check on the text, not a field the contract has today). Exported by the nightly job as an optional view named `supplier_profile` in the export config (`docs/reference/nightly.md`), like `risk_scores`.
- **Test fixtures.** The catalog language (`it` for the 1901 group, `en` for 1902/1906), `de` for the one GmbH, and every 6th account (sorted) left out: 12 `it`, 4 `en`, 1 `de`, 3 missing of 20. The real-scale package: 1901 → `it`, else `en`, every 6th account left out. No other table changes.

## B8. time_terms and item_master.ar_famprod (app side, 3 Nov 2026, #7)
The customer margin the proposal promises is `customer due − (new arrival + T1 + T2)`. Silver's #7 finding: **T1** (arrival → production end) is already the engine rule (need date = planned completion − 1 day, so the new completion carries it); **T2** (production completed → customer shipped) is measured per product family of the produced item. The engine subtracts it in a separate post-parity step (`reference/margin.py`, `docs/reference/post-parity/time-terms.md`).

File `contract/time_terms.parquet`, optional, key `(family)`, reference data (as-of agnostic).

| column | type | rule | meaning |
|---|---|---|---|
| family | VARCHAR | key | product family, as `item_master.ar_famprod` (compared with `upper(trim())`) |
| t2_median_days | DOUBLE | required, ≥ 0 | median calendar days from production completed to customer shipped |
| t2_p80_days | DOUBLE | required, ≥ 0 | 80th percentile of the same |
| n_links | BIGINT | ≥ 0 | production → customer links measured (null allowed) |

- **`item_master.ar_famprod`** (VARCHAR, `artico.ar_famprod`): a new **optional column** of the contract item table. A package without it passes the check and is read as "no family" (all null). **Silver must add it to the item_master export.**
- **Use.** Margin of an as-built link = `customer_due − (new_completion + T2)`; of a BOM link = `−delay_days − T2`. The produced item is the link's production order item (`prod_item`) for as-built demand, the customer line's item for BOM demand. T2 = the family's median (setting `MARGIN_T2=median`, the default) or p80 (`MARGIN_T2=p80`), rounded up to whole days. `MARGIN_T2=off`, no table, no family or no row for the family: T2 = 0, i.e. the reference slack (parity mode). `impact_links` carries `t2_days` and `t2_source` (`median`, `p80` or `none`).
- **Silver must export it** (not yet): one row per family from the as-built history (production completed → customer line shipped), median and p80 in days and the number of links. Silver's #7 numbers: overall median 2 d, p80 8 d; slower families medians 3–13 d, p80s 14–38 d. Exported by the nightly job as an optional view named `time_terms` (`docs/reference/nightly.md`), like `risk_scores`. The values are aggregates over the history, so a replay of 2025 reads terms that include later shipments: accepted as a calibration constant, like the risk model's training (decisions, 3 Nov).
- **Test fixtures.** Families on produced items: fan products `FC`, kits and the sub-assembly `KT` (no `time_terms` row: T2 falls back to 0), `PD0816AA` and `PD0832AA` `AH`, `PD0824AA` `CH`, the other products `HP`; components have none. Terms: HP 2 / 8 (1,840 links), FC 2 / 8 (610), AH 5 / 14 (220), CH 11 / 32 (64). Assigned by code, without the rng: no other table changes. The real-scale package: products `HP`, 1 in 10 `AH`, 1 in 20 `CH`, kits and subs `KT`; the same four terms.

## B10. Working days in the engine output (app side, 9 Nov 2026)
No new input. The engine adds three output columns at the end of its tables (after the T2 columns), always filled, counted on the Italian calendar (`steps/shared/workdays.py`); the calendar columns do not change:

| table | column | type | meaning |
|---|---|---|---|
| impact_links | delay_working_days | BIGINT | `delay_days` in working days: planned completion -> new completion (BOM demand: need date -> need date + delay_days) |
| impact_links | slack_working_days | BIGINT | the customer margin in working days (from due − margin to the due date); null when the margin is null |
| impact_events | max_delay_working_days | BIGINT | the largest `delay_working_days` of the event |

A value that is not 0 in calendar days counts at least ±1 working day, with the same sign. Setting `WORKDAYS=on` (default `off`, the reference) also adds the 3 ship days of a ship date as working days.

## B11. Value of the delay in the engine output (app side, 9 Nov 2026)
No new input column: the engine reads `line_value` and `qty` of `po_lines` and `line_value` of `customer_lines`, already in Part A. Added at the end of the tables, the reference columns unchanged:

| table | column | type | meaning |
|---|---|---|---|
| events | po_line_value, po_line_qty | DOUBLE | the PO line's `line_value` and `qty` (input of `value_po_delayed`) |
| links (supply_demand_links) | customer_line_value | DOUBLE | the linked customer line's `line_value` |
| impact_links | customer_line_value | DOUBLE | the same, on the impact link |
| impact_events | value_customers_late | DOUBLE | sum of `line_value` over the DISTINCT customer lines `(a, n, r)` with a negative margin on a hit link (the lines `customer_lines_hit` counts) and a **positive** `line_value` (credit / return lines are left out); 0 when none; **null** when one of them has no value |
| impact_events | value_po_delayed | DOUBLE | PO `line_value` × delayed qty (`qty_used`, else `po_qty`) / ordered qty (`po_lines.qty`); null when the value or the ordered qty is missing or 0 |

Values are taken as exported, in the order currency: about 2 % of the orders are in a foreign currency and are **not converted**. Credit / return lines (`line_value` ≤ 0) are not counted in `value_customers_late`. Rounded to cents. The proposal, urgency and priority do not read them. Two simplifications: a late customer line counts its whole `line_value` even when part of it already shipped, and on a partial split `value_po_delayed` uses the whole delayed qty, the part arriving first included.

## B12. Stable event key (app side, 16 Nov 2026)

Part A is unchanged: `impact_links` and `impact_events` keep `event_id` only, and parity compares
them on it. The app's engine `events` table (`steps/shared/engine/schema.py` `EVENT_COLUMNS`) adds
`event_key VARCHAR` after `event_id`, built by one function (`steps/shared/engine/keys.py`) from
`delay_events` columns:

- `event_scope = 'line'`: `<email_id>|<line_no>`;
- `event_scope = 'order'`: `<email_id>|<line_no>|<a>|<s>|<n>|<r>`, codes `upper(trim())`, null `s` = `''`.

Why: `event_id` is a row number over (sent_date, email_id, line_no, a, n, r), so one new event for an
older email shifts every later id. The planner decisions in the audit log are keyed by `event_key`.
The key relies on one line-level event per (email_id, line_no); `report.md` counts "events sharing an
event_key" (expected 0; counted, not raised).

## B13. `delay_events.date_status` from the app's own linking (app side, 17 Nov 2026)

With `delay_events.source: store` the app writes `delay_events` itself. Its step 2 confirms a new
date against the email body (`explicit`) or, when the date is only there, the email's **own** PDF
attachments (`explicit_pdf`); a forwarded PDF is context and never confirms a date. Part A lists
no `explicit_pdf`, so the app writes it as `explicit` in `delay_events` (the date is written in the
email the supplier sent). The builder's line rows and the extraction store keep `explicit_pdf`, so
the PDF share can still be measured. Part A's values are unchanged.

27 Nov 2026 (`linking.quoted_dates`, on): when the new part and the own PDFs do not hold the date,
an explicit date in the email's quoted / forwarded blocks confirms it: `explicit_quoted` (block
whose header address is not an Innova domain) or `confirmed_quoted` (writer unknown: no address
in the header); a block from an Innova address never confirms. Both are written as `explicit` in
`delay_events`, as `explicit_pdf`; the line rows and the extraction store keep the detail. Showing
`confirmed_quoted` in the UI needs a Part B column (open).

## B9. email_bodies (app side, 3 Nov 2026, #12)
The contract carries no email text (privacy rule). For the on-prem or demo run only, silver **may** export the text of the emails behind the delay events. File `contract/email_bodies.parquet`, optional, key `(email_id)`, read-only.

| column | type | rule | meaning |
|---|---|---|---|
| email_id | VARCHAR | key | as `delay_events.email_id` |
| body | VARCHAR | required | the email text (plain) |

- **Off by default.** The app shows it only with the setting `SHOW_EMAIL_TEXT=true`, and only in the event detail (`GET /ui/events/{key}/email-text`), as a collapsible "Testo dell'email" card. With the setting off the endpoint answers 404 and the table is never read.
- **Never logged, never exported.** No log line, audit row, CSV / PDF export, assistant answer or draft holds it; the engine never reads it.
- **Silver may export it** for the on-prem or demo run only (the `body_text` of the extraction's email table, for the emails in `delay_events`), as an optional view named `email_bodies`. Never in a package that leaves the silver Mac.
- **Test fixtures.** One short fake Italian text per email of the delay events (order number, item, new date; no names). Not generated at real scale.

**Real data never comes to this laptop.** Silver runs the app's engine on its own contract-format export.

## B14. `export_date` follows the data; `run_date` and `data_through` (app side, 17 Nov 2026)
- The nightly export writes two more manifest fields: `run_date` (its as_of) and `data_through` (the latest `po_lines.d_order / d_first_receipt / d_received`, `production_orders.d_order / d_first_receipt / d_completed`, `customer_lines.d_order / d_first_shipment / d_shipped` not after `run_date`; null when none).
- `export_date` = `data_through` when the data ends more than `export.fresh_within_days` (default 7) before `run_date`, else `run_date`. An ERP copy that stopped (e.g. at 31 Dec 2025) then stamps its real end, and the app refuses later days with its "data ends" notice instead of showing empty days.
- Both fields are optional for the reader: older manifests and silver's exports still open. When present they must be ISO dates (`data_through` may be null) and `data_through` is never after `export_date`.

## B15. Stock on hand: `stock_projection` rows and the engine's stock columns (app side, 20 Nov 2026, #1)
**Setting.** `STOCK_MODE=off|on`, default **`on`** in the engine and in the app since 27 Nov 2026 (`off` for parity runs: the table is never opened and the outputs equal the reference on every earlier column; parity tests pass it explicitly); `STOCK_MAX_AGE_DAYS`, default 3. With `on`: `STOCK_OVERLAP=net|unknown` (default `net`), `STOCK_ITEM=po_line|event` (default `po_line`), `STOCK_BACKFILL=on|off` (default `on`), see "Stock always" below.

**What a row means.** One row = the balance of `item` in `warehouse` at the end of `day`, as known on `snapshot_on`. `day > snapshot_on` is a projection made on `snapshot_on`. The engine reads, for an event, the latest `snapshot_on <= as_of` of the item in the delayed PO line's delivery warehouse, then its latest `day <= as_of`: a row taken or dated after `as_of` is never read. Balances are end-of-day: a movement dated `as_of` is in.

**The reconstructed 2025 table** (built on the data machine, outside git; the package manifest carries a `stock` block with the counts):
- every row has `snapshot_on = day`: one opening row per item × warehouse on 31/12/2024, one row per day the balance changed, none after 31/12/2025, none for 2024;
- a movement counts on `greatest(document date, creation day)`, so a document posted late is not known before it exists; later edits of a line cannot be undone, so the balance is **"ERP stock as last edited", our estimate**, never "what the planner saw";
- warehouses: the main one and the subcontractor warehouses, derived from the data; negative balances are kept as they are; items with a line in another unit than their own are left out (no row = unknown); `safety_stock` is null.

**Engine output.** Seven columns at the end of `impact_events`, all null with `STOCK_MODE=off`:

| column | type | meaning |
|---|---|---|
| stock_qty | DOUBLE | the stock the engine gave to the demands: `max(max(stock_on_hand, 0) - stock_overdue_qty, 0)`; null = unknown. When > 0 it is one arrival on `as_of`, in the run with the delay and in the baseline |
| stock_on_hand | DOUBLE | the balance as read; may be negative |
| stock_overdue_qty | DOUBLE | open component demand of the item the allocation does not serve, served from the stock first: needed before the engine's window (`need < as_of - 7`) with `PAST_DUE_DEMAND=include`; needed before `as_of` with `separate` / `exclude` (29 Nov 2026: those demands are already short and out of the allocation, but still open); 0 when none |
| stock_day | DATE | the day of the balance, never after `as_of` |
| stock_note | VARCHAR | `ok`, `negative` (counted as 0), or why the stock is unknown: `unknown_no_table`, `unknown_before_anchor`, `unknown_stale` (as_of more than `STOCK_MAX_AGE_DAYS` after the table's last `day`), `unknown_item_mismatch` (the email's item is not the PO line's), `unknown_other_warehouse`, `unknown_overlap` (a PO line of the item is partly received at `as_of`), `unknown_no_row` |
| stock_overlap_qty | DOUBLE | (27 Nov 2026) the delayed line's ordered quantity taken out of the stock because the line is partly received at `as_of` (`STOCK_OVERLAP=net`); 0 when not; null = unknown |
| stock_basis | VARCHAR | (27 Nov 2026) how the known reading was made, comma-separated: `backfilled`, `po_line_item`, `delayed_line_netted`, `other_lines_dropped`; null = read directly or unknown |

`stock_qty = max(max(stock_on_hand, 0) - stock_overdue_qty - stock_overlap_qty, 0)`. Known = `stock_qty` is not null. There is no separate `stock_unknown` flag. With stock used and no demand hit, `reason` is "Stock on hand (our estimate) and other supply cover every need before the new date."

**Stock always (app side, 27 Nov 2026).**
- `STOCK_OVERLAP=net`: a PO line of the stock item partly received at `as_of` (first receipt on or before it, last receipt not) no longer makes the stock unknown. The package has no receipt quantity known at `as_of`, so: the delayed line's ordered quantity is taken out of the stock, and another partly received open line is dropped from the other supply. `unknown` = the earlier rule.
- `STOCK_MAX_AGE_BASIS=working|calendar` (default `working`): `STOCK_MAX_AGE_DAYS` counts Italian working days, so a weekend or a holiday bridge does not make the stock stale.
- `STOCK_OVERDUE_MAX_DAYS` (default 180, 0 = no limit): overdue component demand needed more than this many days before as_of no longer takes the stock first.
- `OVERDUE_SUPPLY_MAX_DAYS` (app default 60, 0 = all; engine default none = parity): other open PO lines more than this many days past `d_original` at as_of are not supply.
- Today mode: a delayed line received short by as_of and still open has its receipt known; `max(qty_used - (qty - qty_received), 0)` is taken out of the stock (receipt unknown: `min(qty, qty_used)`).
- `STOCK_WAREHOUSES` (29 Nov 2026; comma-separated warehouse codes, default empty = every warehouse of `stock_projection`): only the rows of these warehouses are readable; a delayed line delivered to another warehouse is `unknown_other_warehouse` (never another warehouse's stock instead). The evidence for the usable set and the open questions are in `docs/reference/decisions.md` (29 Nov 2026).
- `STOCK_ITEM=po_line`: the stock of the delayed PO line's item is read; `event` = the email's item, unknown when it differs. An event without a PO line stays `unknown_item_mismatch`.
- `stock_projection.source` (optional VARCHAR, `reconstructed` | `backfilled`; absent = reconstructed). `innova-agent stock-backfill --data-dir SRC --raw-dir <folder of movmag/testmag/tabcaum _clean.parquet> --out NEW` writes a new data folder whose table also holds the days before the anchor: `on_hand(D) = on_hand(anchor) - legs known in (D, anchor]` (silver's legs and known day), one row per changed day, `snapshot_on = day`, `source = 'backfilled'`. It refuses to write unless the same legs rolled forward give back the source table row for row. The contract manifest gets `stock.backfill` (counts, first day, forward check) and `notes.stock_backfill`. Replay: as safe as the 2025 table ("ERP stock as last edited"), labelled **our estimate (backfilled)**; `STOCK_BACKFILL=off` skips these rows.

**Limits.** Stock is applied to the delayed item only (no stock of sub-assemblies or finished goods); demand is not split by warehouse; minimum stock and reservations are not subtracted; several events on one item and day each see the full stock; the 2025 table ends on 31/12/2025, so a later `as_of` past the max age is unknown until a current-stock view is exported. With `STOCK_ITEM=po_line` the stock may be of the PO line's item while the demand follows the event item (a few events, a linking question).

## B16. Planner-case rules in the engine: past-due demand, overdue supply, need-date basis, accept until, ship days per supplier (app side, 25 Nov 2026)
Five post-parity steps from the 13 planner-decided delay cases (`eval_2026-11-24/planner_cases`, aggregates in `docs/reference/decisions.md`). Each is a setting; at its parity value the outputs equal the reference on every earlier column (parity tests and silver's reruns use those values).

| setting | values | engine default (parity) | app default |
|---|---|---|---|
| `PAST_DUE_DEMAND` (`EngineConfig.past_due_demand`) | `include`, `separate`, `exclude` | `include` | `separate` |
| `OVERDUE_SUPPLY` (`overdue_supply`) | `as_planned`, `at_as_of` | `as_planned` | `at_as_of` |
| `NEED_DATE_BASIS` (`need_date_basis`) | `completion_minus_1`, `production_start` | `completion_minus_1` | `completion_minus_1` |
| `SHIP_DAYS` (`ship_days`, 30 Nov 2026; default 3 again 2 Dec 2026) | days ≥ 0 | 3 | 3 |
| `CONFIRMATION_SHIP_DAYS` (`confirmation_ship_days`, 2 Dec 2026) | days ≥ 0 | — | 0 |
| `SHIP_DAYS_BY_SUPPLIER` (`ship_days_by_supplier`) | `account:days,...` | empty = `ship_days` for all | empty |

- **Past-due demand.** A level-1 / BOM demand whose need date is before `as_of` cannot be served by any arrival from `as_of` on; with stock unknown (0) it is short whatever this delay does. `separate` / `exclude` leave it out of the allocation and the hit (it no longer takes supply from later demands). Higher levels are kept and take their delay from the judged level-1 rows only. `separate` keeps it as an `impact_links` row with no cover, `delay_days = 0`, `hit = false`, `already_short = true`, and counts it per event; `exclude` drops the row. `demands` still counts every `impact_links` row (invariant `event_demands`).
- **Overdue supply.** With `at_as_of` every supply arrival dated before `as_of` (other open PO lines at `d_original`, the delayed line with and without the delay) comes on `as_of`: an open line past its date has not arrived.
- **Need-date basis.** `production_start` reads an extra column `production_orders.d_plan_start_original` (the planned start at creation, a stable date) when the file has it; it is outside the contract spec, so the check neither requires nor refuses it. The export does not carry it (`d_plan_start` is a final value that moves with the order and equals `d_plan_end`), so the option is **unavailable** on the real package: a run with it raises "NEED_DATE_BASIS=production_start needs production_orders.d_plan_start_original". Orders without a value fall back to completion − 1.
- **Accept until.** Always computed (no setting): the latest arrival of the delayed quantity (the later part of a split) that hits no need on or after `as_of`. Only the new column; the proposal values are unchanged. The UI shows "accept until X" next to `accept`.
- **Ship days per supplier.** Setting `SHIP_DAYS_BY_SUPPLIER` (`.env` only, it holds accounts): a listed supplier's ship date + its own days; others + `SHIP_DAYS` (app default 3, the reference; 0 from 30 Nov to 2 Dec 2026, see `docs/reference/decisions.md`). The confirmation check has its own `CONFIRMATION_SHIP_DAYS` (default 0: a ship date as written, `check-v4`). Not learned yet: no values. A setting, not a contract table, so the package and the nightly export are unchanged; it can move to a table once silver measures the values.

**New output columns** (nullable, appended; the readers ignore them when null):

| table | column | type | meaning |
|---|---|---|---|
| impact_links | already_short | BOOLEAN | `separate`: true = needed before as_of, already short, not caused by this delay; false otherwise. Null with `include` / `exclude` |
| impact_events | already_short_demands | BIGINT | `separate`: the event's already-short rows (0 when none); null otherwise. Never added to `demands_hit` |
| impact_events | already_short_qty | DOUBLE | `separate`: their quantity; null otherwise |
| impact_events | accept_until | DATE | see above; null = no demand, nothing moves, or no arrival within the horizon hits a need |

## B18. Need dates of several-line orders, the supplier's other lines, uncertainty flags (app side, 29 Nov 2026)
From the root cause of a missed hit (`docs/reference/decisions.md`, 29 Nov 2026). Each change is a setting; the engine defaults are the reference.

| setting | values | engine default (reference) | app default |
|---|---|---|---|
| `NEED_DATE_LINES` (`need_date_lines`) | `latest`, `earliest` | `latest` | `earliest` |
| `SIBLING_SUPPLY` (`sibling_supply`) | `as_planned`, `with_delay` | `as_planned` | `with_delay` |
| `NEED_DATE_MOVES` (`need_date_moves`) | `off`, `on` | `off` | `off` |

- **Several-line orders.** The components join on the order header `(a, s, n)`; 3 % of headers (2,515) have several lines whose `d_original` span a median 26 days, and the line a component belongs to is not in the export. `latest` (the reference) dates the components by the latest line, `earliest` by the earliest. The planned completion (`d_plan_end`, hence `new_completion`) stays the latest line either way.
- **Sibling supply.** Other open PO lines of the delayed item from the delayed line's supplier (`po_lines.supplier = delay_events.po_supplier`), due before the delayed line's new arrival: `with_delay` makes them arrive with the late line in the run with the delay, on their own date in the baseline. Everything it reads is known on the email day.
- **Cyberplan moves.** `mrp_moves` rows exported on or before as_of (B2) and on or after the order's creation (an older order with the same code is dropped), joined on `upper(trim(CODE)) = upper(trim(production_orders.order_code))`; per line the latest message's `DUEDATE`. With `on` the planned completion follows them; with `off` they only feed `mrp_need_date` and the `mrp_moved` flag: Cyberplan's number shown next to ours, never mixed into it.

**New output columns** (nullable, appended):

| table | column | type | meaning |
|---|---|---|---|
| links, impact_links | need_date_earliest | DATE | the need date by the order's earliest line (= `need_date_latest` on a one-line order and on BOM demand) |
| links, impact_links | need_date_latest | DATE | the need date by the order's latest line (the reference's) |
| links | plan_lines | INTEGER | the order's line count; null on BOM demand |
| links, impact_links | mrp_need_date | DATE | the need date Cyberplan's latest move known by as_of implies (earliest moved line − 1); null = no move |
| impact_events | uncertainty | VARCHAR | comma-separated flags, in this order: `need_date_uncertain`, `mrp_moved`, `stock_decisive`, `supply_uncertain`, `link_uncertain`; null = none (`steps/s09_proposal/uncertainty.py`). An `accept` with a flag is shown "no impact found — check" |

## B17. `email_ids`: the message key of each package email (app side, 28 Nov 2026)

The mail listener (`docs/reference/mail-listener.md`) gives a new email its own id, a hash of its Message-ID (`m-…`); the package's `delay_events.email_id` is the export's number. When the listener reads mail the package was built from (a replay, or a package rebuilt after the listener saw the email), the same email would be on Today twice. File `contract/email_ids.parquet`, optional, key `(email_id)`, read-only:

| column | type | rule | meaning |
|---|---|---|---|
| email_id | VARCHAR | key | as `delay_events.email_id` |
| message_key | VARCHAR | required | `"m-"` + the first 32 hex characters of sha256 of the normalised Message-ID (`<>` and spaces stripped; `mail_store.email_id_for`). A hash: the Message-ID itself is never in the package |

- **Silver / the nightly may export it** as an optional view named `email_ids` (from the extraction's email table: `email_id`, `message_id` hashed as above). Absent table = only package ids that already are message keys (mail first stored by our own mail store) match.
- The API leaves a listener email to the package when the package has delay events under its id, or under a package id whose `message_key` equals the listener's, **sent the same day** (a supplier system that reuses one Message-ID on another day sends another message).
- The synthetic package writes one row per event email (invented Message-IDs); the real-scale generator does not.

## B19. `confirmed_promise`: the supplier's confirmed promise per PO line (app side, 30 Nov 2026)

Not a package table: the app's own Postgres table (migration 0008), written by the confirmation flow (`docs/reference/decisions.md`, 30 Nov 2026) and never exported to the ERP or Cyberplan. Append-only (a trigger rejects UPDATE/DELETE; the app role has SELECT/INSERT only). One row per PO line per action; a document's state is its newest action (`action_id`).

| column | type | rule | meaning |
|---|---|---|---|
| id | BIGINT | key | insert order; the delay case's event id is `800000 + id` |
| action_id | VARCHAR(36) | required | the rows of one action |
| doc_id | VARCHAR(200) | required | the confirmation: confirmations-store email id `:` document number |
| email_id, doc_index | VARCHAR, INTEGER | required | the same, split |
| sent_date | DATE | required | the confirmation email's day (Rome); the case is never before it |
| state | VARCHAR(12) | `confirmed` / `ignored` / `undone` | what the action did |
| source | VARCHAR(10) | `auto` / `planner` | `auto` = a matched check with CONFIRMATIONS_AUTO_RECORD |
| a, s, n, r | VARCHAR(20) | null unless confirmed | the PO line (`r` = the line number as the check names it; matched to the package's `r` by number) |
| line_no | INTEGER | null unless confirmed | the PO line number |
| confirmed_qty | DOUBLE | nullable | the supplier's quantity (sum of a split line; null when not read or several lines confirmed as one) |
| confirmed_date | DATE | nullable | the latest delivery date, as written (`date_kind = as_written`, CONFIRMATION_SHIP_DAYS=0) |
| date_kind | VARCHAR(20) | nullable | `as_written` |
| deliveries | INTEGER | nullable | deliveries the line was confirmed in |
| reason | TEXT | nullable | the planner's reason (required to record a document to check); never in the audit log |
| check_version, reading_version | VARCHAR | required | the check (`check-v4`) and the reading (model/prompt) the values came from |
| actor | VARCHAR(100) | required | the user's email, or `auto-record` |
| sim_id | VARCHAR(64) | nullable | the simulation the action was taken in; null outside one |
| created_at | TIMESTAMPTZ | required | when the row was written |

**Engine read** (`innova_agent/promise_overlay.py`): only the rows of documents whose newest action is `confirmed`, only with `CONFIRMATIONS_STORE` set; a `confirmed_date` later than the PO line's `d_original` is a delay event as of `sent_date`. The MRP dates and the package are never changed.
