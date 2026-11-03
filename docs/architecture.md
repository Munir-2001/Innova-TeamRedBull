# Architecture

The one question the app answers for a buyer or MRP controller:

> *A supplier announced a delay. Does it hurt anyone, whom, by how much, and what should I do?*

Paths below are relative to the repo root. `agent/` is short for `services/agent/src/innova_agent/`, and `web/` for `apps/web/src/`.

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

- **Everything left of the contract package** runs at Innova at night. Today it runs on the silver Mac, which holds the real data.
- **Everything right of it** is this repo's app. It only *reads* the package, and it never writes to the ERP or Cyberplan or sends email.
- **The contract package is the only interface.** Real and synthetic packages have the same format, so the same code runs on both. This laptop uses only synthetic packages from `make seed-synthetic`, or `make seed-real` at real scale.

## The pipeline, step by step

| # | Step | Code | Tests | Run it |
|---|---|---|---|---|
| 1 | **Export** read-only views into the contract package | `agent/nightly/export.py`, `sqlguard.py`, `package.py` | `test_nightly_export.py` | `make nightly` |
| 2 | **Extract** delay events from new emails (LLM, behind the provider interface) | `agent/nightly/extract.py`, `llm_v3.py`, `link.py`, `store.py`, `mailbox.py`; `agent/llm/provider.py` | `test_nightly_extract.py` | `make nightly` |
| 3 | **Score** open PO lines weekly (xgboost + calibrator → `risk_scores`) | `agent/nightly/score.py`, `features.py` | `test_nightly_score.py` | `make nightly` |
| 4 | **Check** the package against the contract | `agent/contract/schema.py`, `reader.py` | `test_contract_reader.py`, `test_contract_chain.py` | `make contract-check` |
| 5 | **Read** as of a day (nothing known later) | `agent/data/base.py` (protocol), `contract_data.py`, `lookup.py` | `test_data_contract.py`, `test_perf_equality.py` | — |
| 6 | **Links:** demands of each event (production orders, BOM, customer lines) | `agent/reference/links.py` | `test_reference_links.py`, `test_reference_prodlt.py`, `test_reference_open_qty.py` | `make impact-run` |
| 7 | **Impact:** allocate supply, extra delay vs baseline, customer slack, proposal, priority | `agent/reference/allocate.py`, `impact.py`, `invariants.py`, `run.py` | `test_reference_impact.py`, `test_reference_run.py` | `make impact-run` |
| 7b | **Margin (post-parity, #7):** customer margin minus T2 (production end → shipment) of the produced item's family; `MARGIN_T2=median\|p80\|off`, `off` = the reference slack | `agent/reference/margin.py` (called from `impact.py`) | `test_reference_margin.py` | `make impact-run` (`--margin-t2`) |
| 8 | **Parity:** compare with silver's reference output (with `--margin-t2 off`) | `agent/reference/compare.py` | `test_reference_compare.py` | `make impact-compare` (`docs/parity-kit.md`) |
| 9 | **Daily run:** the day's emails + predicted-late lines, ranked | `agent/pipeline/run.py`, `triage.py`, `predicted.py`, `pseudo_data.py`, `chain.py` | `test_pipeline*.py` | `make eval-cases` |
| 10 | **Tools:** typed wrappers the UI and the assistant call | `agent/tools/registry.py` + one file per tool | `test_tools*.py` | — |
| 11 | **API** for the screens | `agent/api/events.py`, `drafts.py`, `assistant.py`, `exports.py`, `demo.py`, `access.py` | `test_api_*.py` | `make dev` |
| 12 | **Screens** | `web/app/(app)/page.tsx` (Today), `web/app/(app)/events/[key]/page.tsx` (event detail), `web/components/events/*` | `apps/web/tests/unit/*`, `apps/web/e2e/*` | `make dev`, `make test` |
| 13 | **Assistant:** why / what if / which customers | `agent/assistant/answer.py` (rules), `llm_loop.py` (LLM, behind a setting), `validate.py` | `test_assistant*.py` | `make eval-assistant` |
| 14 | **Decision:** accept / edit / reject, append-only audit | `agent/tools/log_decision.py`, `agent/audit.py`, `agent/api/events.py` | `test_api_events.py` | — |

## Around the chain

| Area | Code | Doc |
|---|---|---|
| Synthetic data generator (normal and real scale) | `agent/fixtures/` | `docs/data-contract.md` |
| Supplier drafts IT/EN (copy / mailto, never sent) | `agent/tools/draft_supplier_email.py`, `web/components/events/draft-box.tsx` | `docs/ui-api-contract.md` |
| CSV / PDF exports | `agent/exports/` | `docs/ui-api-contract.md` |
| Roles and per-planner scoping (behind settings) | `agent/roles.py`, `scoping.py`, `api/access.py`, `api/admin.py` | `docs/decisions.md` |
| Demo mode (synthetic, or real data on silver) | `agent/demo.py`, `api/demo.py`, `web/components/events/demo-panel.tsx` | `docs/demo.md` |
| Evidence: replay, workload, what-if, value | `agent/evidence/` | `docs/evidence-sims.md` |
| Labelling scorer for the hand-labelled emails | `agent/labels/` | `docs/label-score.md` |
| Performance bench | `agent/bench.py` | `docs/perf.md` |
| Italian / English UI | `web/lib/i18n/`, `web/lib/format.ts`; agent side `api/localize.py` | `docs/decisions.md` |

## v1 screens and code (kept in place)

Before the impact chain, the app was a follow-up tracker (phases 1–4, 26–27 Oct). Part of it is still live:

| What | Code | Status |
|---|---|---|
| Orders at risk, Customer deliveries at risk | `web/app/(app)/orders`, `customers`; `agent/api/ui.py` → `agent/readmodel/` | final screens 3 and 4 (CLAUDE.md); not yet on the impact outputs |
| Follow-ups (preview + approval queue) | `web/app/(app)/followups`; `agent/api/queue.py`, `queue.py`, `engine/` (trigger rules, `run.py`), `importer/`; `make import`, `make replay` | v1, parked; in the sidebar with a badge |
| Inbox | `web/app/(app)/inbox`; `agent/readmodel/` | v1, parked; in the sidebar with a badge |
| Suppliers + supplier page, supplier-KPI CSV | `web/app/(app)/suppliers`; `agent/readmodel/supplier_stats.py` | parked (scorecard pages) |
| Settings (thresholds read-only, users, supplier assignments) | `web/app/(app)/settings`; `agent/api/admin.py`, `planners.py` | assignments drive planner scoping; the rest parked |
| Component gallery | `web/app/(app)/dev/ui` | dev tool, hidden in production builds |

These are parked under CLAUDE.md "Parked until the chain works end to end". They stay in `app/` because they are in the sidebar and share `readmodel/` with the final screens; the cleanup of 3 Nov removed only what nothing used (`docs/decisions.md`, "Repo cleanup part B").

## Silver Mac vs this repo

| | Silver Mac | This repo (any laptop) |
|---|---|---|
| Data | real Innova data, read-only | synthetic only |
| Runs | nightly jobs on real data, LLM, risk model training, parity and evidence runs | the app, tests, demo |
| Shares | schemas and aggregate reports | code |

The same code runs in both places. Silver runs the commands from the docs (`docs/parity-kit.md`, `docs/nightly.md`, `docs/demo.md`) and reports aggregates in the GitHub issues.

## Where to start reading

1. `docs/architecture.md` (this page): the map.
2. `agent/reference/impact.py`: the core rule, how a delay becomes late customer lines and a proposal.
3. `agent/pipeline/run.py`: one day of work.
4. `web/app/(app)/page.tsx`: what the planner sees.
