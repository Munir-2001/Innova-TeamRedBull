# Team guide: what happens, step by step

This page follows one supplier delay from the email to the planner's decision. Each step gives:
- what goes **in**
- which **code** does it
- what comes **out**
- the **command** that runs it
- **who** runs it

The checklist at the end says who does what next. For the code-level map, see [architecture.md](architecture.md); for every folder and file explained, see [file-index.md](../file-index.md).

Paths: `agent/` = `system/agent/src/innova_agent/`, `web/` = `system/web/src/`.

## The flow in one line

```
emails + ERP  →  ① nightly jobs  →  contract package  →  ② engine  →  ③ daily list  →  ④ screens  →  planner decides
 (Innova)          (silver today)      (DATA_DIR)          (impact)      (Today)          (web app)        (logged)
```

---

## ① Nightly: from Innova's systems to the contract package

These run on the silver Mac today; at Innova they become one scheduled job (`make nightly`).

| Step | In | Code | Out | Run |
|---|---|---|---|---|
| **1. Export** | Read-only ERP and Cyberplan views (POs, production orders, customer lines, BOM, pegging) | `steps/s01_email_in/export.py`, `sqlguard.py` (SELECT only), `package.py` | A **contract package**: one parquet file per table plus `MANIFEST.json`, in `packages/<night>/contract/` | `make nightly CONFIG=…` |
| **2. Extract** | New emails in the purchasing mailbox (.mbox or maildir) | `steps/s02_delay_event/extract.py`, `llm_v3.py` (silver's prompt), `link.py`; the LLM behind `agent/llm/provider.py` | Delay events (type, new date, quantity, PO reference), stored insert-only in `extraction/extract.duckdb` | `make nightly` |
| **3. Score** | Open PO lines in the package; the risk model files (xgboost + calibrator + model card) | `steps/s08_supplier_score/score.py`, `features.py` | The `risk_scores` table: p_late, expected slip and top reasons per open line, every Monday | `make nightly` |
| **4. Check** | The new package | `steps/shared/contract/schema.py`, `reader.py` | Pass or fail. Only a passing package becomes `current`; otherwise yesterday's stays | `make contract-check` |

**The contract package** is the only thing the app reads. It has the same format with the live data (under `DATA_DIR`) or the generated test fixtures (`make seed-synthetic`). Its tables:

| Group | Tables |
|---|---|
| Purchasing | `po_lines`, `delay_events`, `supplier_item_leadtimes`, `supplier_profile` (supplier language) |
| Production | `production_orders`, `production_components`, `bom_header`, `bom_line`, `item_master` |
| Customers | `customer_lines`, `prod_to_customer`, `mrp_pegging`, `mrp_moves` |
| Other | `stock_projection`, `risk_scores`; after #30 also `time_terms` (T2 per product family) and `email_bodies` (optional) |

Full column list: [contract_v3_schema.md](contract_v3_schema.md).

---

## ② The engine: who does the delay hurt?

Pure, tested code. It reads the package **as of the email date**, so it never uses anything known later.

| Step | In | Code | Out |
|---|---|---|---|
| **5. Links** | The delay event, the PO line, other open PO lines for the item, production orders needing the item, the BOM, customer pegging | `steps/pipeline/build_links.py` (`s06_production_orders/demand.py`, `bom.py`, `s07_customer_orders/customer_links.py`) | The **demands**: which production orders and customer lines need this item, and by when |
| **6. Allocation** | Demands, sorted by need date; supply in arrival order (the delayed line at its new date) | `steps/s05_stock_and_other_supply/allocate.py`, `impact.py` | Each demand's cover date, with and without the delay. **Only the extra delay counts** |
| **7. Customer margin** | New completion of each production order; customer due date; T2 = production end → shipment, per product family (#30) | `steps/s06_production_orders/production.py`, `s07_customer_orders/margin.py` (#30) | **Margin per customer line** = due − (new completion + T2). Negative means late |
| **8. Proposal** | The margins, the shortage and the supplier's history | `steps/s09_proposal/proposal.py`, `urgency.py`; `agent/tools/propose_action.py` | **Action** (accept / chase / ask partial / chase + reconfirm customers), **urgency** (High / Medium / Low), **priority**, the rules that fired |

- **Commands:** `make impact-run` runs the engine on a whole package. Its outputs are `impact_events.parquet`, `impact_links.parquet` and `report.md`, aggregates only.
- **Parity check:** `make impact-compare` compares our engine with silver's reference ([parity-kit.md](parity-kit.md)).
- **Checks on every run:** `steps/shared/engine/invariants.py` makes sure no quantity is negative, no allocation exceeds supply, every margin recomputes from its parts, and nothing after as_of is read.

---

## ③ The daily list

| Step | In | Code | Out |
|---|---|---|---|
| **9. Daily run** | The day's delay emails (announced) and the Monday risk list, top 50 (predicted) | `innova_agent/pipeline/run.py`, `triage.py`; `steps/s08_supplier_score/predicted.py` | **Today's list**: every item through steps 5–8, ranked by urgency, then worst margin, then priority. Predicted items are marked *our estimate* |
| **10. Draft** | The proposal, the event and the supplier's language | `agent/tools/draft_supplier_email.py` | A draft email (Italian or English) with the PO, item, quantity and dates; **never sent** |

- **Checks:** `make eval-cases` writes the 20 fixed test cases (`system/evals/delay_cases.jsonl`). `make eval-assistant` checks the assistant's tool use (`system/evals/assistant_tools.jsonl`).

---

## ④ The screens and the planner

| Step | In | Code | Out |
|---|---|---|---|
| **11. API** | The daily run | `agent/api/events.py`, `drafts.py`, `assistant.py`, `exports.py`, `demo.py` | JSON for the screens, plus CSV and PDF exports |
| **12. Today** | Today's list | `web/app/(app)/page.tsx`, `web/components/events/today-list.tsx` | The day's emails first, then predicted lines. Counters act as filters |
| **13. Event detail** | One item | `web/app/(app)/events/[key]/page.tsx`, `impact-tree.tsx`, `decision-panel.tsx`, `draft-box.tsx` | The impact tree, margins, supplier card, proposal and draft |
| **14. Assistant** | One item and the planner's question | `agent/assistant/answer.py` (rules), `llm_loop.py` (LLM, behind a setting) | Answers to "why / what if / which customers", every number checked against the tools |
| **15. Decision** | Accept / edit / reject, with a reason | `agent/tools/log_decision.py`, `agent/audit.py` | A row in the **append-only audit log** (Postgres). Nothing is written to the ERP or sent |

Run it: `make dev`, then open http://localhost:3000 (the demo is at `/?demo=1`).

---

## ⑤ Proof and evidence (silver, on real history)

| What | In | Code | Out | Doc |
|---|---|---|---|---|
| Replay, workload, what-if, value | A contract package; costs YAML | `agent/evidence/` | `<name>.md` and `<name>.csv`, aggregates only | [evidence-sims.md](evidence-sims.md) |
| Labelling score | The 4 hand-labelled sheets plus the key | `agent/labels/` | `label_score.md` and `.csv`: precision, recall, accuracy with confidence intervals | [label-score.md](label-score.md) |
| Performance | The real-scale package | `agent/bench.py` | `bench.json` and `bench.md` | [perf.md](perf.md) |

Real numbers come back only as aggregates in the GitHub issues and the numbers register (#14).

---

## Team checklist

**Everyone, once**
- [ ] Read this page, then [architecture.md](architecture.md) and [CONTRIBUTING.md](../../CONTRIBUTING.md).
- [ ] Run it: `make setup`, then `make dev`, then open `/?demo=1` and click the 4 demo cases.

**Every change**
- [ ] Branch from `main` (`feat/…`, `fix/…`, `docs/…`).
- [ ] `make test` passes.
- [ ] Open a PR and link its issue. Merge, then delete the branch.
- [ ] Record any non-obvious choice in [decisions.md](decisions.md).

**Silver Mac (real data), next runs**
- [ ] Once: `make env PROFILE=silver DATA_DIR=/abs/path/to/real-data` (or, with an existing `.env`, set `MACHINE=silver`, `DATA_DIR`, `DEMO_REAL_DATA=true` by hand), then `make whereami` shows ✓.
- [ ] Re-run `impact-run` and `impact-compare` on `main` for the post-parity fixes and the time terms (#10, #7): [post-parity/](post-parity/).
- [ ] Export `time_terms`, `item_master.ar_famprod` and `supplier_profile` (#7, #12).
- [ ] Run `make nightly` on real data and share risk_v2's model card (#23): [nightly.md](nightly.md).
- [ ] `make bench` (#24), `label-score` (#21), the evidence commands (#22).
- [ ] The real-data demo on a 2025 day: [demo.md](demo.md).
- [ ] When the GPU is free: `make eval-assistant PROVIDER=ollama`.

**Innova (due 13 Nov)**
- [ ] Stock snapshot, plus the meaning of reason codes 703, 705 and 709 (#1).
- [ ] Business effect and planner workload (#15).
- [ ] Urgency rules, plus 10–20 real delay emails with what the planner did (#4).
- [ ] Data questions:
  - the customer date fields (#2)
  - `ar_codappr`
  - the supplier article code map
  - the closed flag `C`
  - users and their roles
- [ ] Whether to show the predicted-late lines; a machine for the on-prem install (#23).

**Status of everything:** issue #19 and the open issues on GitHub.
