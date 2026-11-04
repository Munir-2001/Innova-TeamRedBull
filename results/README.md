# Results pack (aggregated, no raw data)

Generated 27 Oct 2026 from Innova's ERP export (Jan 2024 – Dec 2025) and the planning mailbox, with the pipeline in `pipeline/`.
Contains only aggregates and internal IDs (supplier account numbers, item codes). No email text, no LLM summaries, no person or company names, no prices or spend.
**Confidential to the team and Innova — private repo only.**

| File | What it is |
|---|---|
| supplier_scorecard.csv | Per supplier account: lines, received, items, % >7 d late vs original / current date, median and p90 days late, % date changed, % partial, planned vs actual lead time |
| supplier_item_leadtimes.csv | Supplier × item pairs with ≥3 receipts: planned vs actual lead time, p80 actual, gap, % late |
| supplier_group_summary.csv | By account group (1901 / 1902 / 1906 …) |
| po_lateness_by_month.csv | Purchase-order lines by order month: % >7 d late vs original promise, median days late |
| customer_lateness_by_month.csv | Customer-order lines by order month: % on time vs requested, % >7 d late vs confirmed |
| po_data_issues.csv | Counts of PO entry problems (zero lead time, closed without receipt, …) |
| impact_chain_summary.csv | Production orders with/without a late component: % production late, % customer late |
| email_link_coverage.csv | Emails linked to POs by linking method and confidence (rules pass) |
| email_signals_vs_lateness.csv | PO lines by email signal (delay notice / Innova chased / …) vs lateness |
| llm_event_mix.csv, llm_reason_mix_change_emails.csv | Local-LLM reading of supplier emails: event types; stated reasons on emails that change the plan (snapshot, run still finishing) |
| model_metrics.json, model_importance_*.csv | XGBoost late-delivery model: test metrics (Apr–Dec 2025) and feature importance |

Definitions: late = more than 7 days after the reference date; actual date = date of the receiving/shipping document. Details in `docs/context/06-analytics-pipeline.md` and `09-model-and-impact-results.md`.
To regenerate: run the pipeline on the real data (`$DATA_DIR`), then the export queries (`system/silver/export_results.py`, silver only).
