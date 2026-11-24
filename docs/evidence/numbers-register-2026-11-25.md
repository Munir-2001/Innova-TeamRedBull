# Numbers register (25 Nov 2026), masked copy (#14, #18)
Masked copy of the data machine's Innova_Work/docs/numbers-register-2026-11-25.md: aggregates only, no codes, names or email text. Source paths are on the data machine (Innova_Work/); the data machine copy is the master.

Supersedes numbers-register-2026-11-03.md (kept unchanged). New rows first; the 3 Nov rows follow as they were
(their sources did not change).

## New rows, 24-25 Nov 2026
Columns: value, script (+ md5, first 8 hex), source table, as-of / date range, caveat, issue. Paths are relative to `Innova_Work/` unless they start with `repo:`. Commit = the app repo commit the CLI ran from.

### Extraction (LLM readings)
| # | Number | Value | Script (md5) | Source table | As-of / range | Caveat | Issue |
|---|---|---|---|---|---|---|---|
| X1 | 300 random emails: readings ok | v3pdf (Qwen 2.5 14b, body + PDFs) 292/292 ok, 521 lines; silver (v2/v3 notes) 168 of 300 present, 184 lines | eval_2026-11-24/run_eval.py (5a66d89e), random300/compare_random300.py (fba81257) | eval_2026-11-24/random300/stores (readings), silver's v2 notes | mailbox 2024-2025; run 24 Nov | silver read only supplier emails, so 132 of the 300 have no silver reading; v3 (body only) not run on this sample | #4 |
| X2 | 300 random: fields filled (share of lines) | v3pdf order 94.0%, item 89.1%, qty 88.9%, new date 58.5%; silver order 54.9%, item 16.3%, qty 47.3%, new date 100% | idem | idem | idem | "filled" is not "correct"; silver keeps only lines with a new date | #4 |
| X3 | 300 random: silver vs v3pdf agreement (168 emails both read) | event type 73%, affects delivery 85%, same new dates 60%, same order numbers 24% | idem | idem | idem | consistency, not accuracy; no human labels (labelling skipped 17 Nov) | #4 |
| X4 | 300 random: prompt size v3pdf | tokens p50 2,126, p95 4,495, max 5,913 | idem | idem | idem | Ollama prompt tokens | #4, #59 |
| X5 | 100 most impactful delay emails: Haiku vs silver | 89 read by both; same event type 53%, affects delivery 71%, same new dates 18%, same order numbers 43% | eval_2026-11-24/run_eval_haiku.py (c0be7bba), impactful100/select_impactful.py (8e1f9af2), impactful100/compare_impactful.py (1543f2b4) | impactful100/stores, silver's v3 readings | delay emails 2024-2025 with the largest engine impact; run 24 Nov | Haiku reads body + PDFs, silver body only; consistency, not accuracy; selection by impact, not random | #4, #56 |
| X6 | Haiku vs the app's delay events (same 89 emails) | finds all order numbers 59% (39/66), at least one 61%; finds all new dates 71% (63/89), at least one 78% | idem | idem + contract delay_events | idem | the delay events are silver's v2 links, not ground truth | #4, #56 |
| X7 | Haiku cost / speed on these emails | 410,496 tokens in, 73,161 out (89 emails); in p50 4,329, max 7,897; 2.5 s p50 per email | idem | impactful100/run_haiku.log | 24 Nov | cloud run under the NDA consent guard | #56 |
| X8 | Haiku vs Qwen on the 300 random emails | **TODO: placeholder** | (another agent) | | | to be filled by the agent running the Haiku 300 comparison | #56 |

### Impact engine and replay
| # | Number | Value | Script (md5) | Source table | As-of / range | Caveat | Issue |
|---|---|---|---|---|---|---|---|
| T1 | T2 coverage | time_terms 13 families; 97.8% of produced items (30,695/31,400) and 99.8% of links with a customer slack (95,669/95,854) get a T2; mean T2 on those links 4.9 d (median) / 14.8 d (p80) | eval_2026-11-24/t2/build_t2_package.py (d17457d4), compare_t2.py (eaa749b4); T7 from pipeline/backtest_pegging_tterms.py (f96043fe) | t2/package/contract time_terms, item_master.ar_famprod (artico) | T2 terms from 2024-2025 history; 816 events | terms include later shipments (calibration constant) | #7 |
| T2 | Customer lines late, T2 off / median / p80 (announced) | 5,654 / 6,072 / 6,676 distinct lines (+7.4% / +18.1%); events with a late customer 289 / 292 / 298 | idem; `innova-agent impact-run` at dev ad8acf4 | t2/runs/*/impact_links, impact_events | 816 events, as of each email day | stock off, calendar days; customer date d_original | #7 |
| T3 | Same, risk mode | 8,704 / 9,206 / 9,758 lines; events 387 / 392 / 404 | idem | idem | idem | idem | #7 |
| T4 | Slack on hit links p50 (announced), off / median / p80 | -5 / -12 / -19 d; share < 0: 84.2% / 90.1% / 98.6% | idem | idem | idem | idem | #7 |
| T5 | Events whose proposal changes vs off | median 3 (announced) / 5 (risk); p80 9 / 17; all chase -> ask_partial or chase+reconfirm | idem | idem | idem | allocation, cover, hit unchanged (checked) | #7 |
| T6 | Line backtest, off vs median (announced) | flagged lines > 7 d late 64.4% -> 54.6%; recall of late lines 55.6% -> 88.7% (p80: 47.8%, 98.1% = base rate) | idem | runs/*/report.md | shipped lines, hindsight scoring only | p80 flags almost every line: not a usable default | #7 |
| T7 | Evidence replay with T2 off vs median | alerts/day 47.66 both; precision 80.3% both; truly-late lines caught by either 1,976 -> 2,842 of 16,030 (12.3% -> 17.7%) | `innova-agent evidence replay` at ad8acf4 | t2/replay_off, replay_median | 2025-04-07 to 2025-12-31, 193 working days, top 50/week | "caught" = listed line with slack < 0, so T2 raises it partly by definition | #7, #22 |
| L1 | Live replay gates (store vs export) | G1 parity 816/816; G2 link agreement 98.9% (716/724, 95.0% with silver's hindsight rows); high-confidence links 99.1%; impossible links 0/1,136; G4 announced precision 82.6% (n 334) vs 80.0% (n 235); G5 365 days x2, 0 differences | `innova-agent link-replay`, `simulate`, `evidence replay` at f82db50 | eval_2026-11-18/SUMMARY.md (8a659c5e) | 2025 replay; 18-19 Nov | G3 hand check and G6 three nights still open | #49 |
| L2 | Store replay: truly-late lines caught by an announced alert | 1,875 (store) vs 1,321 (export) of 16,030 | idem | eval_2026-11-18/g4-evidence-store/replay.md | 2025-04-07 to 2025-12-31 | store = the app's own linking of silver's readings | #49 |
| L3 | Stock on vs off (2025 events, announced) | events with customer lines late 124 -> 109; customer lines late (sum) 3,609 -> 2,083; production orders hit 2,180 -> 1,084 | `innova-agent impact-run --stock` | eval_2026-11-20/stock-on-vs-off-2025.md | 318 events of 2025 | reconstructed stock, our estimate; usable warehouses to confirm | #49 |

### Value (placeholder costs)
| # | Number | Value | Script (md5) | Source table | As-of / range | Caveat | Issue |
|---|---|---|---|---|---|---|---|
| V1 | Review load | 11.0 review units and 1.4 chases per working day -> 121 h/yr reviewing, 53 h/yr saved by drafted chases | `innova-agent evidence value` at 15d4abf, costs repo:system/agent/config/costs.example.yaml | evidence_app_2026-11-02/value.md (fe9a8b0c) | 2025-04-07 to 2025-12-31 | **PLACEHOLDER costs** (3 min per review, 10 min per chase) | #22, #15 |
| V2 | Late customer lines avoided per year | 447 / 671 / 1,117 (save rate 20 / 30 / 50%) | idem | idem | idem | save rate is an assumption | #22 |
| V3 | EUR per year | **do not use**: placeholder 500 EUR per late line | idem | idem | idem | only Innova's figures (#15) may replace it | #15 |

### Customer date sensitivity (#2: the field is an assumption, `d_original`)
| # | Number | Value | Script (md5) | Source table | As-of / range | Caveat | Issue |
|---|---|---|---|---|---|---|---|
| C1 | Customer lines on time, by date field | **d_original 30.8%** (used); d_requested 48.9%; d_confirmed 77.4%; d_due 61.9% | eval_2026-11-24/customer_date/customer_date_sensitivity.py (f28b3ae2) | innova_analytics.customer_lines | shipped lines with d_original Feb 2024 - Dec 2025 (108,031) | **sensitivity**: d_confirmed and d_due are final values (move with the order); explains the old 48.8 / 77.5% figures | #2, #14 |
| C2 | Customer lines > 7 d late, by date field | **d_original 38.2% (41,228)**; d_requested 29.4%; d_confirmed 11.2%; d_due 13.5% | idem | idem | idem | idem | #2, #14 |
| C3 | Engine: customer lines late, d_original vs d_confirmed | announced 5,654 vs 3,350; risk 8,704 vs 5,868; events with a late customer 289 vs 232 / 387 vs 332 | idem + `impact-run` (T2 off) at ad8acf4 | customer_date/runs | 816 events | sensitivity only (final-value field), never a replay result | #2, #14 |
| C4 | Engine line flag, d_original vs d_confirmed (announced) | flagged lines late 64.4% vs 19.0%; not flagged 34.9% vs 15.3% (lift 1.85x vs 1.24x) | idem | idem | idem | idem | #2, #14 |

### Planner test and models (to fill)
| # | Number | Value | Script (md5) | Source table | As-of / range | Caveat | Issue |
|---|---|---|---|---|---|---|---|
| P1 | Planner agreement with the proposal | **TODO** | repo:docs/evidence/planner-test-script.md | audit log of the session | session date | n planners | #15 |
| P2 | Time to decision in the tool vs today | **TODO** | idem | idem | idem | planner's own estimate for today | #15 |
| M1 | LightGBM vs XGBoost risk model | **TODO: placeholder** (Fatima) | | | test Apr-Dec 2025 | | #3 |

## Rows carried from 3 Nov 2026
Rule: a number goes on a slide only if it is in this table, with its caveat. Re-generate from the source, never copy from older docs.
Data: Innova ERP + Cyberplan + purchasing mailbox, Jan 2024 - Dec 2025. "Late" = shipped/received more than 7 days after the
ORIGINAL promised date, unless stated (customer date field still to confirm with Innova, request 4).

## Baseline: how things are today
| # | Number | Value | Definition | Source | Caveat |
|---|---|---|---|---|---|
| N1 | Customer lines on time vs original date | 30.8% (61.8% within 7 d) | shipped customer lines due Feb 2024-Dec 2025 (108,031) | innova_analytics.customer_lines | replaces the old 47 / 48.8 / 65 / 77.5% figures; depends on the date field |
| N2 | Customer lines > 7 d late | 38.2% (41,228) | same universe | idem; model/impact_evidence_2026-10-30/A_problem_size.csv | idem |
| N3 | PO lines on time vs supplier's first promise | 45.2% (73.3% within 7 d) | received PO lines due 2024-2025 (85,673) | innova_analytics.po_lines | - |
| N4 | Open PO lines > 7 d late (risk model base rate) | 36% | weekly snapshots, Apr-Dec 2025 test | model/metrics_asof.json | open, not yet overdue lines |
| N5 | Emails / supplier emails classified | 35,827 / 11,434 | archive 2024-2025; LLM pass v2 | emails, email_llm_notes | - |
| N6 | Supplier emails announcing a delay | ~774 (~7%) | new date + delay notice + partial | email_llm_notes | LLM classification |
| N7 | Innova reply in the same thread to a delay email | 48% (371/774), median 1.4 h, 73% within 24 h | any later email from an Innova address in the thread | emails | may include internal forwards; phone not visible |
| N8 | Late customer lines caused by a late supplier delivery | 32% (5,261 of 16,435, Apr-Dec 2025) | as-built: a component supplied late by a PO line | impact_evidence_2026-10-31/C | attribution uses as-built links (scoring only) |

## What the system does
| # | Number | Value | Definition | Source | Caveat |
|---|---|---|---|---|---|
| S1 | LLM extraction accuracy | event 97%, item 92%, order 90%, new date 85%, qty 83% | 200-email sample | v3c autocheck | machine-checked; hand labels pending (#4/#21) |
| S2 | Wave-2 values supported by email text | order 79%, item 74%, qty 99%, date 81% | 100 random wave-2 emails | model/wave2_sample_100_autocheck_fulltext.csv | literal text match |
| S3 | Emails linked to orders | 15,615 | relink v2 | model/relink.duckdb | - |
| S4 | Delay events | 816 on 665 PO lines (v1, parity base); 1,142 on 920 (v2) | dated line events | delay_events, delay_events_v2 | includes confirmations/shipping notices with dates |
| S5 | Email new date within 7 d of real receipt | 70.4% (v1), 71.5% (v2) | delay events | idem | - |
| S6 | Events hitting production / reaching customers | 314 / 293 (announced), 423 / 389 (+ supplier slip); v2: 414/386, 586/542 | impact engine | impact_v0*, impact_v2* | stock unknown = 0 |
| S7 | Emails to read: all supplier emails -> delay events | 11,400 -> ~800 (-93%) | | | - |
| S8 | App engine vs reference (parity) | 816/816 events identical, both modes | parity kit on real data | parity_2026-11-02 | - |

## How good it is (evidence)
| # | Number | Value | Definition | Source | Caveat |
|---|---|---|---|---|---|
| E1 | Customer-line flag, no hindsight | flagged 61.9% late (59.5-64.1) vs safe 36.0% (34.2-37.8); lift 1.7x | late = > 7 d after customer due; links known on the email day | evidence_2026-10-31b/B5 | 95% bootstrap CI |
| E2 | Same, Cyberplan-linked lines only | 64.8% vs 22.4% (2.9x) | | idem | - |
| E3 | Same, all links (headline used before) | 64.8% vs 34.8% (v1); 64.7% vs 34.0% (v2) | | impact_v0 / v2 backtest | includes as-built links |
| E4 | Warning vs Cyberplan's first reaction | median 5 d earlier (IQR 1-9), 64% >= 3 d | late lines hit by an emailed delay | impact_evidence_2026-10-30/B | only 25% of lines have a Cyberplan message after the email |
| E5 | Email warning before customer due / before shipment | median 4 d / 21 d | idem | idem | - |
| E6 | Reach: supplier-caused late lines caught | email 11.7%; risk 11.4-18.8%; either 22.1-28.7% | Apr-Dec 2025 | impact_evidence_2026-10-31/C | as-built attribution |
| E7 | Risk warning before customer due / before supplier's own email | median 44-56 d / 37-52 d | idem | idem | - |
| E8 | Risk model, test Apr-Dec 2025 | PR-AUC 0.674, ROC-AUC 0.815; top-50/week precision 73.8% (app replay: 76.5%, CI 74.5-78.3) vs 36% base, 64% simple rule | | model/risk_v2_2026-11-01/model_card.json; evidence_app_2026-11-02/workload | tuning added ~0 |
| E9 | Days-late prediction | MAE 10.4 d vs 12.8 d baseline (-19%) | | idem | - |
| E10 | Workload | ~1.2 announced + ~10 predicted alerts per working day (top 50/week) | | evidence_app_2026-11-02 | - |
| E11 | What-if: late customer lines avoided | 392 / 589 / ~980 (save rate 20/30/50%) of 16,030; 1,959 caught before due | Monte Carlo 1,000 runs | evidence_app_2026-11-02/whatif | save rate is an assumption |
| E12 | Production-order flag | without stock 18.0% vs 17.7%; WITH stock (warehouse 1) 29.1% vs 17.6% (1.65x) | late > 7 d; stock 31/12/2025 rolled back to the email day | model/impact_v0c_wh1.duckdb; run-log 2026-11-01 Stock | usable warehouses to confirm with Innova |
| E13 | Alarms removed by stock | events hitting production 315 -> 213 (-32%); chase+reconfirm 66 -> 35 | | impact_v0b vs v0c_wh1 | - |

## Do NOT use
- T2 at p80 as a default (#7, T6): it flags almost every linked line.
- The T2 replay "caught" gain (T7) without its caveat (more lines with slack < 0 by definition).
- Any number computed with d_confirmed / d_due as the customer date as a headline (C1-C4 are sensitivity only).
- Haiku or Qwen agreement rates (X3, X5) as accuracy: they are consistency between two readers.
- Any EUR figure (evidence_app value.md uses placeholder costs).
- "89% of delay emails unanswered" / "11% reply" (wrong; see N7).
- "97% precision" at event level (base rate 95%).
- Old customer on-time figures 47 / 48.8 / 65 / 77.5%.
