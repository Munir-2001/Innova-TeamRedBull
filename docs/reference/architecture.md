# Architecture

The one question the app answers for a buyer or MRP controller:

> *A supplier announced a delay. Does it hurt anyone, whom, by how much, and what should I do?*

Paths below are relative to the repo root. `agent/` is short for `system/agent/src/innova_agent/`, and `web/` for `system/web/src/`.

## The system on one page

```mermaid
flowchart LR
  subgraph SRC["Innova (read-only)"]
    MAIL[("Purchasing mailbox")]
    ERP[("ERP + Cyberplan views")]
  end

  subgraph NIGHT["Nightly job · make nightly"]
    EXP["1 · export<br/>views → contract package"]
    EXT["2 · extract<br/>LLM reads new emails"]
    SCO["3 · score<br/>weekly risk model"]
  end

  PKG[("Contract package<br/>DATA_DIR · read-only")]

  subgraph ENGINE["Impact chain · deterministic"]
    DATA["ChainData<br/>as_of-safe reads"]
    REF["Reference engine<br/>links → allocate → impact"]
    RUN["Daily run<br/>announced + predicted"]
    TOOLS["9 tools"]
  end

  subgraph APP["App"]
    API["Agent API (FastAPI)"]
    WEB["Web (Next.js)<br/>Today · event detail · assistant"]
    PG[("Postgres<br/>decisions · audit · users")]
  end

  PLANNER(["Planner decides<br/>accept / edit / reject"])

  ERP --> EXP --> PKG
  MAIL --> EXT --> PKG
  PKG --> SCO --> PKG
  PKG --> DATA --> REF --> RUN --> TOOLS --> API --> WEB --> PLANNER
  PLANNER -->|"logged, append-only"| PG
  API --- PG
```

- **Everything left of the contract package** runs at Innova at night. Today it runs on the silver Mac, on the live data.
- **Everything right of it** is this repo's app. It only *reads* the package, and it never writes to the ERP or Cyberplan or sends email.
- **The contract package is the only interface.** The app reads the live package from the local files under `DATA_DIR`. The tests use generated test fixtures in the same format (`make seed-synthetic`, or `make seed-real` at real scale).

## The pipeline, step by step

| # | Step | Code | Tests | Run it |
|---|---|---|---|---|
| 1 | **Export** read-only views into the contract package | `steps/s01_email_in/export.py`, `sqlguard.py`, `package.py` | `test_nightly_export.py` | `make nightly` |
| 2 | **Extract** delay events from new emails (LLM, behind the provider interface) | `steps/s02_delay_event/extract.py`, `llm_v3.py`, `link.py`, `store.py`, `mailbox.py`; `agent/llm/provider.py` | `test_nightly_extract.py` | `make nightly` |
| 3 | **Score** open PO lines weekly (xgboost + calibrator → `risk_scores`) | `steps/s08_supplier_score/score.py`, `features.py` | `test_nightly_score.py` | `make nightly` |
| 4 | **Check** the package against the contract | `steps/shared/contract/schema.py`, `reader.py` | `test_contract_reader.py`, `test_contract_chain.py` | `make contract-check` |
| 5 | **Read** as of a day (nothing known later) | `steps/shared/data/base.py` (protocol), `contract_data.py`, `lookup.py` | `test_data_contract.py`, `test_perf_equality.py` | — |
| 6 | **Links:** demands of each event (production orders, BOM, customer lines) | `steps/pipeline/build_links.py` (calls `s06_production_orders/demand.py`, `bom.py`, `s07_customer_orders/customer_links.py`) | `test_reference_links.py`, `test_reference_prodlt.py`, `test_reference_open_qty.py` | `make impact-run` |
| 7 | **Impact:** allocate supply, extra delay vs baseline, customer slack, proposal, priority | `steps/pipeline/impact_event.py` (calls `s04_new_date/arrival.py`, `s05_stock_and_other_supply/shortage.py`, `allocate.py`, `s06_production_orders/production.py`, `s07_customer_orders/margin.py`, `s09_proposal/proposal.py`), `shared/engine/invariants.py`, `run.py` | `test_reference_impact.py`, `test_reference_run.py` | `make impact-run` |
| 7b | **Margin (post-parity, #7):** customer margin minus T2 (production end → shipment) of the produced item's family; `MARGIN_T2=median\|p80\|off`, `off` = the reference slack | `steps/s07_customer_orders/margin.py` (called from `pipeline/impact_event.py`) | `test_reference_margin.py` | `make impact-run` (`--margin-t2`) |
| 8 | **Parity:** compare with silver's reference output (with `--margin-t2 off`) | `steps/shared/engine/compare.py` | `test_reference_compare.py` | `make impact-compare` (`docs/reference/parity-kit.md`) |
| 9 | **Daily run:** the day's emails + predicted-late lines, ranked | `innova_agent/pipeline/run.py`, `triage.py`, `chain.py`; `steps/s08_supplier_score/predicted.py`, `steps/shared/data/pseudo_data.py` | `test_pipeline*.py` | `make eval-cases` |
| 10 | **Tools:** typed wrappers the UI and the assistant call | `agent/tools/registry.py` + one file per tool | `test_tools*.py` | — |
| 11 | **API** for the screens | `agent/api/events.py`, `drafts.py`, `assistant.py`, `exports.py`, `demo.py`, `access.py` | `test_api_*.py` | `make dev` |
| 12 | **Screens** | `web/app/(app)/page.tsx` (Today), `web/app/(app)/events/[key]/page.tsx` (event detail), `web/components/events/*` | `system/web/tests/unit/*`, `system/web/e2e/*` | `make dev`, `make test` |
| 13 | **Assistant:** why / what if / which customers | `agent/assistant/answer.py` (rules), `llm_loop.py` (LLM, behind a setting), `validate.py` | `test_assistant*.py` | `make eval-assistant` |
| 14 | **Decision:** accept / edit / reject, append-only audit | `agent/tools/log_decision.py`, `agent/audit.py`, `agent/api/events.py` | `test_api_events.py` | — |

## Around the chain

| Area | Code | Doc |
|---|---|---|
| Test fixture generator (normal and real scale) | `agent/fixtures/` | `docs/reference/data-contract.md` |
| Supplier drafts IT/EN (copy / mailto, never sent) | `agent/tools/draft_supplier_email.py`, `web/components/events/draft-box.tsx` | `docs/reference/ui-api-contract.md` |
| CSV / PDF exports | `agent/exports/` | `docs/reference/ui-api-contract.md` |
| Roles and per-planner scoping (behind settings) | `agent/roles.py`, `scoping.py`, `api/access.py`, `api/admin.py` | `docs/reference/decisions.md` |
| Demo mode (on the live package) | `agent/demo.py`, `api/demo.py`, `web/components/events/demo-panel.tsx` | `docs/reference/demo.md` |
| Evidence: replay, workload, what-if, value | `agent/evidence/` | `docs/reference/evidence-sims.md` |
| Labelling scorer for the hand-labelled emails | `agent/labels/` | `docs/reference/label-score.md` |
| Performance bench | `agent/bench.py` | `docs/reference/perf.md` |
| Italian / English UI | `web/lib/i18n/`, `web/lib/format.ts`; agent side `api/localize.py` | `docs/reference/decisions.md` |

## v1-origin code still in use

Before the impact chain, the app was a follow-up tracker (phases 1–4, 26–27 Oct). The restructure of 4 Nov retired its Inbox, Follow-ups, Suppliers and `/dev/ui` screens to `archive/parked/`. What the final screens still use stays here:

| What | Code | Status |
|---|---|---|
| Orders at risk, Customer deliveries at risk | `web/app/(app)/orders`, `customers`; `agent/api/ui.py` → `agent/readmodel/` | final screens 3 and 4 (CLAUDE.md); not yet on the impact outputs |
| Line detail follow-up preview, trigger thresholds, line priority | `agent/readmodel/followups.py`, `agent/engine/` (`rules.py`, `guards.py`, `priority.py`) | shown in the Orders line detail and on Settings |
| Settings (thresholds read-only, users, supplier assignments) | `web/app/(app)/settings`; `agent/api/admin.py`, `planners.py` | assignments drive planner scoping |
| Reference import into Postgres | `agent/importer/`; `make import` | `/health` and Settings show the last import |

## Data machine vs team laptops

| | Data machine (silver Mac, later Innova's server) | Team laptops (covered by the NDA) |
|---|---|---|
| Data | live Innova data, read-only, local files under `DATA_DIR` | a local copy of the live package under `DATA_DIR`; generated test fixtures for the tests |
| Runs | nightly jobs on live data, LLM, risk model training, parity and evidence runs | the app, tests, demo |
| Shares | the live package, only under the NDA and outside git | code |

The same code runs in both places. Silver runs the commands from the docs (`docs/reference/parity-kit.md`, `docs/reference/nightly.md`, `docs/reference/demo.md`) and reports aggregates in the GitHub issues.

## Where to start reading

1. `docs/reference/architecture.md` (this page): the map.
2. `steps/pipeline/impact_event.py`: the core rule, how a delay becomes late customer lines and a proposal (one call per step).
3. `system/agent/src/innova_agent/pipeline/run.py`: one day of work.
4. `web/app/(app)/page.tsx`: what the planner sees.
