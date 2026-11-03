# Repo map: every folder and file explained

## How to read this map

- Each section is one folder. The folder's job comes first, then a table with one line per file.
- ⭐ marks the 10 files a newcomer should read first. Start with them, in the order of the list just below.
- For *how the pieces run together* read [team-guide.md](team-guide.md) and [architecture.md](architecture.md). This page only says *what each file is*.

**Path legend.** Paths in a table are relative to the folder in the section heading. In running text, `agent/` = `services/agent/src/innova_agent/` and `web/` = `apps/web/src/`.

**Read first (⭐):**
[README.md](../README.md) ·
[CLAUDE.md](../CLAUDE.md) ·
[Makefile](../Makefile) ·
[docs/team-guide.md](team-guide.md) ·
[docs/architecture.md](architecture.md) ·
[agent/reference/links.py](../services/agent/src/innova_agent/reference/links.py) ·
[agent/reference/impact.py](../services/agent/src/innova_agent/reference/impact.py) ·
[agent/pipeline/run.py](../services/agent/src/innova_agent/pipeline/run.py) ·
[web/app/(app)/page.tsx](../apps/web/src/app/(app)/page.tsx) (Today) ·
[web/app/(app)/events/[key]/page.tsx](../apps/web/src/app/(app)/events/[key]/page.tsx) (event detail)

### The folders on one picture

```mermaid
flowchart TD
  ROOT["repo root"]
  ROOT --> WEB["apps/web<br/>Next.js app"]
  ROOT --> AGENT["services/agent<br/>Python engine + API"]
  ROOT --> INFRA["infra<br/>Docker stack"]
  ROOT --> DOCS["docs<br/>plans and guides"]
  ROOT --> EVALS["evals<br/>fixed test cases"]
  ROOT --> CONFIG["config<br/>nightly config example"]
  ROOT --> RESULTS["results<br/>real-data aggregates"]
  ROOT --> PIPE["pipeline<br/>rebuilds results"]

  WEB --> WAPP["src/app<br/>screens and routes"]
  WEB --> WCOMP["src/components<br/>screen building blocks"]
  WEB --> WLIB["src/lib<br/>API client, i18n, helpers"]
  WEB --> WE2E["e2e<br/>browser tests"]

  AGENT --> PKG["src/innova_agent"]
  PKG --> NIGHTLY["nightly<br/>export, extract, score"]
  PKG --> CONTRACT["contract<br/>package schema check"]
  PKG --> DATA["data<br/>as_of-safe reads"]
  PKG --> REF["reference<br/>impact engine"]
  PKG --> PIPELINE["pipeline<br/>the daily run"]
  PKG --> TOOLS["tools<br/>nine typed tools"]
  PKG --> ASSIST["assistant<br/>why and what-if"]
  PKG --> API["api<br/>HTTP endpoints"]
  PKG --> V1["v1 group<br/>readmodel, engine, queue"]
```

---

## Top level

### Root files

| File | What it is |
|---|---|
| ⭐ [`README.md`](../README.md) | What the app does, how to run it on synthetic data, the short repo map |
| ⭐ [`CLAUDE.md`](../CLAUDE.md) | Project rules for the coding agent and for people: data and privacy rules, the engine spec, the chain, the UI scope |
| [`CONTRIBUTING.md`](../CONTRIBUTING.md) | How we work: branch from `main`, PR, `make test` must pass |
| [`PRODUCT.md`](../PRODUCT.md) | Product brief used by the design tooling: who the users are, their job, the platform |
| [`DESIGN.md`](../DESIGN.md) | The design system: standard shadcn/ui in the Vercel style; tokens live in `web/app/globals.css` |
| ⭐ [`Makefile`](../Makefile) | Every developer command (`make help` lists them): setup, dev stack, tests, seeding, engine runs, evals, nightly |
| [`docker-compose.yml`](../docker-compose.yml) | Only includes `infra/docker/compose.yaml`, so `docker compose` works from the root |
| [`.env.example`](../.env.example) | Template of the environment settings; `make env` copies it to `.env` with generated secrets |
| [`.gitignore`](../.gitignore) | Keeps real data, `.env`, local silver exports and build output out of git |

### Top-level folders

| Folder | What it is for |
|---|---|
| [`apps/`](../apps/) | The web app, in [`apps/web/`](../apps/web/) (Next.js) |
| [`services/`](../services/) | The Python service, in [`services/agent/`](../services/agent/): the impact engine, the daily run, the tools and the HTTP API |
| [`infra/`](../infra/) | Docker Compose stack and the Postgres init script |
| [`config/`](../config/) | Example YAML for the nightly jobs |
| [`evals/`](../evals/) | Fixed test cases for the daily pipeline and the assistant (synthetic) |
| [`docs/`](../docs/) | Plans, contracts, how-tos, decisions and progress; index in [`docs/README.md`](README.md) |
| [`results/`](../results/) | Aggregated numbers from the real data (no rows), for the team only |
| [`pipeline/`](../pipeline/) | The script that rebuilds `results/` from real data (runs on silver only) |
| [`.claude/`](../.claude/) | Claude Code project skills (the design skill), see the last section |
| [`.impeccable/`](../.impeccable/) | Working files of the design tool, see the last section |

There is no `.github/` folder: CI is `make test`, run locally before a merge.

---

## services/agent/

The Python service (3.12, FastAPI, DuckDB, SQLAlchemy). It reads the contract package, runs the impact engine, ranks the day's items and serves the screens.

### How data moves through the packages

```mermaid
flowchart LR
  NIGHTLY["nightly"] -->|"contract package"| CONTRACT["contract + data"]
  CONTRACT -->|"as_of reads"| REF["reference"]
  REF -->|"impact links and events"| PIPE["pipeline"]
  PIPE -->|"the day's list"| TOOLS["tools"]
  TOOLS -->|"typed answers"| API["api"]
  API -->|"JSON"| WEB["apps/web"]
  API --- ASSIST["assistant"]
  API --- EXPORTS["exports"]
  API -->|"decisions"| AUDIT["audit log in Postgres"]
```

### `services/agent/` root

| File | What it is |
|---|---|
| [`pyproject.toml`](../services/agent/pyproject.toml) | Package definition, dependencies, the `innova-agent` command, and the pytest, ruff and mypy settings |
| `uv.lock` | Locked dependency versions (uv) |
| `Dockerfile` | Image of the agent API (runs uvicorn on port 8000) |
| `.dockerignore` | Files left out of the Docker build |
| `alembic.ini` | Alembic settings; the DB URL comes from the app config |
| `alembic/env.py` | Runs the migrations against `DATABASE_URL` |
| `alembic/script.py.mako` | Template for a new migration file |
| `config/rules.json` | v1 follow-up trigger thresholds (days without confirmation, risk score and so on); read by the v1 engine and the Settings page |
| `config/costs.example.yaml` | Example cost figures for `innova-agent evidence value` |

### `services/agent/alembic/versions/`

Postgres migrations, in order. Postgres holds users, the audit log and the v1 follow-up tables, never the engine's data.

| File | What it adds |
|---|---|
| `0001_initial.py` | Users, the append-only audit log, the jobs table |
| `0002_reference_import.py` | Reference tables loaded by `innova-agent import`, the import log, planner assignments |
| `0003_follow_up.py` | v1 follow-ups: engine candidates and their approval steps |
| `0004_app_role.py` | A restricted DB role for the app: it may only read and append to the audit log |
| `0005_follow_up_eml.py` | Where an approved v1 follow-up was exported as `.eml` (nothing is sent) |
| `0006_role_model_v2.py` | Roles buyer, mrp_controller and sales; planner assignments by buyer code (reversible) |

### `services/agent/src/innova_agent/`

The packages below are in pipeline order. `__init__.py` files only mark a package (and hold its one-line purpose), so they are not listed, except here: [`__init__.py`](../services/agent/src/innova_agent/__init__.py) holds the package version.

#### `services/agent/src/innova_agent/nightly/`: from Innova's systems to the contract package

Runs on the silver Mac today (`make nightly`). Doc: [nightly.md](nightly.md).

| File | What it does |
|---|---|
| `runner.py` | Runs export → extract → score in order, logs each step, and switches `current` to the new package only if all pass |
| `cli.py` | The `innova-agent nightly` command; prints step counts, never values |
| `config.py` | Reads and validates the nightly YAML (`config/nightly.example.yaml`) |
| `export.py` | Step 1: builds the contract package from read-only ERP and Cyberplan views |
| `sqlguard.py` | Lets only a single SELECT / WITH statement reach the source database |
| `package.py` | Writes, copies and updates a contract package (parquet files + `MANIFEST.json`) |
| `mailbox.py` | Reads new emails from an .mbox file or a maildir, read-only |
| `extract.py` | Step 2: the LLM reads each new email and stores delay events, insert-only |
| `llm_v3.py` | The extraction prompt and output schema, ported from silver (prompt v3) |
| `clean.py` | Cleans each extracted line (dates, quantities, PO references), ported from silver |
| `link.py` | Finds the PO lines an extracted email line may be about |
| `store.py` | The extraction store: a DuckDB file keyed by message-id, insert-only |
| `features.py` | Risk-model features of the open PO lines as of a Monday |
| `score.py` | Step 3: weekly risk scores of the open PO lines (`risk_scores`), appended to the package |

#### `services/agent/src/innova_agent/contract/`: the package format

Doc: [data-contract.md](data-contract.md), column list in [contract_v3_schema.md](contract_v3_schema.md).

| File | What it does |
|---|---|
| `schema.py` | Every table of the contract, its columns, keys and enums: one definition used everywhere |
| `reader.py` | Checks a package against the schema and opens it read-only (`make contract-check`) |
| `export_schema.py` | Writes `schema.py` out as Markdown (`docs/contract_v3_schema.md`) |

#### `services/agent/src/innova_agent/data/`: reading the package as of a day

| File | What it does |
|---|---|
| `base.py` | `ChainData`: the one interface the engine and tools read through, with the as_of rules |
| `contract_data.py` | `ContractData`: `ChainData` over a contract package; builds the engine tables once and serves them per event |
| `lookup.py` | Fast per-line lookups (sorted, normalised copies of PO lines and stock) used by `contract_data.py` |

#### `services/agent/src/innova_agent/reference/`: the impact engine

Ported from silver's `build_supply_demand_links.py` and `build_impact_v0.py`; parity-checked. Doc: [parity-kit.md](parity-kit.md).

| File | What it does |
|---|---|
| ⭐ [`links.py`](../services/agent/src/innova_agent/reference/links.py) | Step 1: for each delay event, finds every production order and customer line that needs the delayed item (the demands), plus the item's other open PO lines, as of the email date |
| `allocate.py` | Gives supply to demands in need-date order; a demand is covered when cumulative supply reaches cumulative demand |
| ⭐ [`impact.py`](../services/agent/src/innova_agent/reference/impact.py) | Per event: extra delay vs baseline, new production completion, customer slack, proposal, urgency and priority |
| `margin.py` | Post-parity: customer margin minus T2 (production end → shipment) per product family; `MARGIN_T2=off` gives the reference slack |
| `invariants.py` | Checks every run: no negative short qty, no over-allocation, slack recomputes, nothing after as_of |
| `run.py` | Runs the engine over a whole package and writes `impact_events`, `impact_links` and `report.md` (`make impact-run`) |
| `compare.py` | Compares our run with silver's reference, aggregates only (`make impact-compare`) |
| `schema.py` | Shared engine config and column lists |

#### `services/agent/src/innova_agent/pipeline/`: the daily run

| File | What it does |
|---|---|
| ⭐ [`run.py`](../services/agent/src/innova_agent/pipeline/run.py) | `run_daily_triage(data, as_of)`: the day's announced delays plus the predicted-late lines, each through the engine, ranked |
| `triage.py` | Flow 1: the day's emails → their delay events and PO links |
| `predicted.py` | Turns the week's top risk scores into pseudo delay events (marked "our estimate") |
| `pseudo_data.py` | A `ChainData` that also knows the day's predicted pseudo-events |
| `chain.py` | Flow 2: runs the tools for one item in the fixed order (arrival, stock and supply, impact, supplier history, proposal, draft) |
| `calls.py` | Calls a tool through the registry and raises if it fails (a failure here is a bug) |
| `options.py` | The knobs of the daily run (how predicted lines are picked, top 50 by default), from settings or tests |
| `models.py` | Shapes of the daily run: `DailyRun`, `DayItem`, the summary |
| `cases.py` | The 20 synthetic eval cases written to `evals/delay_cases.jsonl` (`make eval-cases`) |
| `case_runner.py` | Runs the daily pipeline over one package, cached per day, to pick and record the cases |
| `case_copies.py` | Package copies for the eval cases the default synthetic package cannot show |

#### `services/agent/src/innova_agent/tools/`: the nine typed tools

What the pipeline, the API and the assistant call. Each tool has typed input and output.

| File | What it does |
|---|---|
| `registry.py` | The nine tools by name: their schemas for the assistant and one traced `call` entry |
| `models.py` | Pydantic input and output models of all nine tools |
| `context.py` | `ToolContext`: the data and decision log every tool runs against |
| `_common.py` | Shared helpers: key mapping, arrival modes, re-slip, arrival parts |
| `read_email.py` | The delay events of one email as the engine sees them (no email body) |
| `find_po_line.py` | Candidate PO lines for an email or an order number |
| `expected_arrival.py` | When the delayed line really arrives: announced date plus ship days, plus the supplier's p80 re-slip in `with_slip` mode; two parts on a partial split |
| `stock_and_supply.py` | Free stock at as_of (unknown for now) and the item's other open PO lines |
| `impact.py` | The engine's answer for one event (wraps `agent/reference/impact.py`) |
| `supplier_history.py` | The supplier's lateness on lines received before as_of, and its p80 re-slip |
| `propose_action.py` | The engine's proposal, with urgency and the rules that fired (never recomputed) |
| `draft_supplier_email.py` | One draft to the supplier per action, Italian or English; never sent |
| `log_decision.py` | Appends the planner's accept / edit / reject to the audit log |

#### `services/agent/src/innova_agent/assistant/`: the panel on the event detail

Rule-based first; the LLM loop is behind a setting.

| File | What it does |
|---|---|
| `answer.py` | The rule-based assistant: routes the question, runs a fixed tool sequence, renders and checks the answer |
| `router.py` | Keyword router: question → kind (why, what if, which customers) and language |
| `what_if.py` | Reads a date and an optional share or quantity from a what-if question |
| `templates.py` | Answer templates in English and Italian; every number comes from a tool |
| `validate.py` | Checks that every number in an answer matches a tool output |
| `llm_loop.py` | The model-driven loop (max 6 tool calls), with fallback to the rules |
| `context.py` | The data an item's tools read, including its pseudo-event when predicted |
| `models.py` | Request and answer shapes of the assistant endpoint |
| `text.py` | Text helpers (accent-insensitive matching) for the router, what-if parser and validator |
| `evals.py` | Tool-use evals of the model loop over `evals/assistant_tools.jsonl` (`make eval-assistant`) |

#### `services/agent/src/innova_agent/api/`: HTTP endpoints

| File | What it serves |
|---|---|
| `main.py` | Builds the FastAPI app and mounts every router |
| `deps.py` | Shared dependencies: DB session, internal-token check |
| `access.py` | Who is asking, what they may do and which suppliers they may see |
| `events.py` | Today and the event detail: the day's items, one item, its links, decisions and the decision itself |
| `events_schemas.py` | Request and response shapes of `events.py` |
| `drafts.py` | The supplier draft of an event per language, and logging its copy / open |
| `assistant.py` | `POST /ui/events/{key}/assistant` |
| `exports.py` | Today list and decision log as CSV or PDF |
| `demo.py` | Demo cases and demo reset |
| `admin.py` | Admin: which suppliers or buyer codes each user is assigned |
| `localize.py` | Italian and English display text for the engine's English strings, and the one-line reason |
| `auth.py` | Internal endpoints the web uses to check credentials and re-check the session |
| `health.py` | `GET /health`: DB, Ollama and last import status |
| `ui.py` | v1 read API (lines, suppliers, inbox, customer deliveries, settings, search); still used by Orders, Customers, Suppliers, Inbox and Settings |
| `queue.py` | v1 follow-up queue endpoints (approve, edit, reject, undo); used by the Follow-ups screen |

#### `services/agent/src/innova_agent/llm/`: the LLM behind an interface

| File | What it does |
|---|---|
| `provider.py` | The provider interface, the fake provider for tests and the Ollama provider |
| `scripted.py` | Providers that replay a script, for tests and evals without an LLM |

#### `services/agent/src/innova_agent/exports/`: CSV and PDF

| File | What it does |
|---|---|
| `tables.py` | Builds the exported tables (Today list, decision log, supplier KPIs) from what the app shows |
| `labels.py` | Column labels and number formats per language (Italian uses `;` and `1.234,5`) |
| `render.py` | Turns a table into CSV or PDF bytes |
| `fonts/` | Geist font files for the PDF, plus their licence `fonts/OFL.txt` |

#### `services/agent/src/innova_agent/` single files: demo, roles, scoping

| File | What it does |
|---|---|
| `demo.py` | Demo mode: picks the demo cases from the package and writes the append-only reset marker |
| `roles.py` | The one permission table: roles and capabilities, sent to the web too |
| `scoping.py` | Per-planner scoping (`PLANNER_SCOPING=on`): filters the day's run to a buyer's suppliers |

#### `services/agent/src/innova_agent/evidence/`: proof on history (silver)

Doc: [evidence-sims.md](evidence-sims.md).

| File | What it does |
|---|---|
| `cli.py` | The `innova-agent evidence <replay, workload, whatif, value>` command |
| `replay.py` | Replays the daily pipeline over working days and scores it with hindsight |
| `truth.py` | Hindsight truth for scoring only; never feeds a run |
| `workload.py` | How many predicted-late lines each selection rule would alert per week |
| `whatif.py` | Monte Carlo of late customer lines avoided |
| `value.py` | Hours and euros per year, from the replay and the what-if plus a costs YAML |
| `stats.py` | Small statistics helpers (mean, quantiles) |
| `report.py` | Writes `<name>.md` and `<name>.csv`, aggregates only |

#### `services/agent/src/innova_agent/labels/`: scoring the hand-labelled emails

Doc: [label-score.md](label-score.md).

| File | What it does |
|---|---|
| `cli.py` | The `innova-agent label-score` command |
| `read.py` | Loads the labelling sheets and the key |
| `score.py` | Compares extraction with the labels, into aggregate records |
| `metrics.py` | Confusion counts, Wilson interval, Cohen's kappa |
| `report.py` | Writes `label_score.md` and `label_score.csv` |

#### `services/agent/src/innova_agent/fixtures/`: synthetic data

Every name and code here is invented.

| File | What it does |
|---|---|
| `chain_world.py` | Builds the synthetic supply chain: items, BOMs, customers, production orders, POs |
| `chain_events.py` | Adds the delay events and the named test cases to that world |
| `chain_tables.py` | Turns the world into the contract tables |
| `chain_writer.py` | Writes the synthetic contract package to `$DATA_DIR/contract/`, refusing a real-data folder |
| `chain_scale.py` | The real-scale synthetic package (`make seed-real`) for performance work |
| `chain_scale_sql.py` | The SQL steps of the real-scale package, one per table group |
| `catalog.py` | Invented suppliers, items and email snippets (Italian / English) |
| `scenario.py` | v1: simulates POs and the supplier email traffic around them |
| `export.py` | v1: turns that simulation into the analytics-store tables of `docs/data-dictionary.md` |
| `writer.py` | v1: writes the synthetic analytics store with the real `DATA_DIR` layout (read by `agent/readmodel/`) |

#### `services/agent/src/innova_agent/bench.py`

| File | What it does |
|---|---|
| `bench.py` | `make bench`: wall time, peak memory and API latency on one package; aggregates only ([perf.md](perf.md)) |

#### v1 packages and files (before the impact chain)

The follow-up tracker of 26–27 Oct. Still used by the Orders, Customers, Follow-ups, Inbox, Suppliers and Settings screens (see [architecture.md](architecture.md), "v1 screens").

##### `services/agent/src/innova_agent/readmodel/`: v1 read model, used by `agent/api/ui.py` (Orders, Customers, Suppliers, Inbox, Settings)

| File | What it does |
|---|---|
| `store.py` | Read-only DuckDB / parquet access to the v1 analytics store in `DATA_DIR` |
| `service.py` | Builds every v1 read-API response from the store and the domain rules |
| `domain.py` | Pure rules per PO line: open or not, promises, state, thread state, risk reasons |
| `followups.py` | Follow-up preview rules and templates |
| `supplier_stats.py` | Supplier scorecard metrics as of a date |
| `config.py` | Thresholds for state, risk and follow-up preview |
| `schemas.py` | Response models of the v1 read API |

##### `services/agent/src/innova_agent/engine/`: v1 trigger engine, used by Follow-ups (`make replay`)

| File | What it does |
|---|---|
| `rules.py` | Loads the trigger thresholds from `services/agent/config/rules.json` |
| `guards.py` | Which trigger candidates may become follow-ups today |
| `priority.py` | v1 priority = risk × impact × urgency |
| `run.py` | `innova-agent replay --as-of`: runs the engine for a date and stores the candidates |

##### `services/agent/src/innova_agent/importer/`: v1 importer (`make import`)

| File | What it does |
|---|---|
| `run.py` | Loads reference data from `DATA_DIR` into Postgres, with row counts |
| `sources.py` | Maps raw `DATA_DIR` columns to the names the app reads |

##### `services/agent/src/innova_agent/`: shared single files (v1 origin, still used)

| File | What it does |
|---|---|
| `queue.py` | v1 follow-up queue actions (approve, edit, reject, undo), each audited |
| `drafting.py` | v1 follow-up draft text from facts; its rephrase check is also used by `agent/tools/draft_supplier_email.py` |
| `planners.py` | Planner assignments (supplier account, buyer code → user); used by scoping and Settings |
| `jobs.py` | The jobs table; `/health` reads the last import from it |
| `users.py` | User accounts and password checks (argon2id) |
| `audit.py` | Writes the append-only audit log |
| `models.py` | SQLAlchemy models of the Postgres tables |
| `db.py` | DB engine and session factory |
| `config.py` | All runtime settings, from the environment and `.env` |
| `machine.py` | `MACHINE=laptop\|silver` and the real-data lock: on a laptop, data not marked synthetic is refused |
| `whereami.py` | `innova-agent whereami`: profile, DATA_DIR, synthetic/real marker, flags (no data shown) |
| `cli.py` | The `innova-agent` command and its subcommands |
| `logging_setup.py` | JSON logging, with email addresses scrubbed |
| `workdays.py` | Working days on the Italian calendar, supplier closures, and today in Rome |

### `services/agent/tests/`

pytest, synthetic data only. Grouped by what they test.

| Area | Files (one line each) |
|---|---|
| Setup and helpers | `conftest.py`: DB fixtures (separate `innova_test` DB) · `tools_helpers.py`: shared synthetic package for tool tests · `nightly_helpers.py`: fake ERP source, synthetic mbox, tiny risk model · `readmodel_helpers.py`: hand-made line facts · `fixtures_labels.py`: synthetic labelling sheets with expected scores |
| nightly | `test_nightly_export.py`: step 1 from read-only views · `test_nightly_extract.py`: step 2 with the scripted provider · `test_nightly_clean.py`: line cleaning and PO candidates · `test_nightly_score.py`: step 3 with a tiny xgboost model · `test_nightly_runner.py`: step order, stop on failure, atomic `current` switch |
| contract | `test_contract_reader.py`: a valid package passes, each defect is reported · `test_contract_chain.py`: synthetic package matches the contract · `test_contract_optional.py`: optional parts (`ar_famprod`, `time_terms`, `email_bodies`) · `test_contract_schema_doc.py`: the schema doc equals the code · `test_supplier_profile.py`: the optional supplier-language table end to end |
| data | `test_data_contract.py`: `ContractData` reads and as_of rules · `test_perf_equality.py`: fast paths return exactly the slow-path output · `test_risk_scores.py`: the latest Monday's scores on or before as_of |
| reference | `test_reference_links.py`: events, demands, customer links · `test_reference_allocate.py`: allocation semantics · `test_reference_impact.py`: the per-event loop · `test_reference_margin.py`: margin minus T2 · `test_reference_invariants.py`: each broken rule is named · `test_reference_run.py`: whole-package run · `test_reference_compare.py`: parity comparison · `test_reference_cases.py`: end-to-end named cases · `test_reference_open_qty.py`: other PO lines supply their open qty · `test_reference_prodlt.py`: production lead time without hindsight |
| pipeline | `test_pipeline.py`: daily run vs reference, tool order, predicted items · `test_pipeline_cases.py`: the 20 eval cases |
| tools | `test_tools_read.py`: the read tools · `test_tools_impact.py`: arrival, impact, proposal vs the reference run · `test_tools_draft_log.py`: drafts and the decision log · `test_supplier_drafts.py`: drafts per action and language |
| assistant | `test_assistant.py`: rule-based router, what-if, templates, validator · `test_assistant_llm.py`: model loop with the scripted provider |
| api | `test_api.py`: `/health` and `/auth/verify` · `test_api_events.py`: Today and event endpoints · `test_api_demo.py`: demo cases and reset · `test_api_email_text.py`: optional email text · `test_exports.py`: CSV and PDF · `test_localize.py`: IT / EN display text · `test_reason_line.py`: the one-line reason · `test_today_in_rome.py`: today is the Italian date |
| roles and scoping | `test_roles.py`: role × capability table, migration 0006 · `test_scoping.py`: scoping across the endpoints · `test_app_role.py`: the app DB role may only append to the audit log · `test_users_audit.py`: users, passwords, audit log |
| demo | `test_demo_real_data.py`: demo on a copy marked real |
| evidence, labels, bench | `test_evidence_replay.py` · `test_evidence_sims.py` · `test_label_score.py` · `test_bench.py` |
| fixtures | `test_fixtures.py`: v1 synthetic store (schema, determinism, as_of) · `test_chain_scale.py`: real-scale generator on a tiny factor · `test_export_results.py`: `pipeline/export_results.py` on a tiny synthetic store |
| machine | `test_machine_lock.py`: laptop / silver × synthetic / real at every opening point, `whereami` |
| llm, logging, cli, workdays | `test_llm_provider.py`: Ollama status and rephrase calls (mocked) · `test_logging.py`: email scrubbing in logs · `test_cli.py`: seed and create-user commands · `test_workdays.py`: Italian calendar and closures |
| v1 read model and API | `test_ui_api.py`: v1 read API shapes · `test_readmodel_domain.py` · `test_readmodel_followups.py` · `test_readmodel_impact.py` · `test_readmodel_scores.py` · `test_readmodel_cache.py` · `test_supplier_stats.py` · `test_lines_sort.py` · `test_lines_scope_all.py` · `test_counts.py`: sidebar badges · `test_search_wildcards.py` · `test_sent_thread.py` · `test_data_dir_paths.py` · `test_data_signature.py` · `test_planners.py` |
| v1 engine, queue, importer | `test_engine.py` · `test_engine_run.py` · `test_queue.py` · `test_drafting.py` · `test_importer_run.py` · `test_importer_sources.py` |
| Real-data gates (skipped here) | `test_gate1_real_data.py` · `test_gate4_real_data.py`: run only where the real export exists |

---

## apps/web/

Next.js (App Router, TypeScript strict), Tailwind and shadcn/ui. Italian by default, English on the toggle. Every agent call goes through `web/lib/api/client.ts` on the server.

### Screen → component → API call

```mermaid
flowchart LR
  TODAY["Today page"] --> TL["today-list"]
  TODAY --> TC["today-counters"]
  TODAY --> EM["export-menu"]
  TODAY --> DP["demo-panel"]
  TODAY -->|"GET /ui/events"| AG["agent API"]
  DETAIL["Event detail page"] --> IT["impact-tree"]
  DETAIL --> DEC["decision-panel"]
  DETAIL --> DB["draft-box"]
  DETAIL --> AP["assistant-panel"]
  DETAIL -->|"GET /ui/events/key, links, draft"| AG
  DEC -->|"POST decision"| AG
  AP -->|"POST assistant"| AG
  EM -->|"GET exports"| AG
```

### `apps/web/` root

| File | What it is |
|---|---|
| `package.json` | Dependencies and scripts: dev, build, lint, typecheck, test (Vitest), test:e2e (Playwright, two passes) |
| `pnpm-lock.yaml` | Locked dependency versions |
| `next.config.ts` | Next.js settings, including the security headers |
| `tsconfig.json` | TypeScript settings (strict) |
| `eslint.config.mjs` | Lint rules |
| `vitest.config.mts` | Unit-test settings and coverage threshold |
| `playwright.config.ts` | e2e settings: starts a real agent API on the test DB and the Next dev server |
| `components.json` | shadcn/ui generator settings |
| `AGENTS.md` | Note written by `next dev` for coding agents: read the bundled Next.js docs before coding |
| `Dockerfile` | Production image of the web app |
| `.dockerignore`, `.gitignore` | Files left out of the image and of git |
| `public/.gitkeep` | Keeps the empty `public/` folder |
| `scripts/lighthouse-a11y.mjs` | Lighthouse accessibility check of a few screens, light and dark |
| `scripts/real-screenshots.mjs` | Screenshots on real data into a git-ignored folder (silver only) |

### `apps/web/src/` top files

| File | What it does |
|---|---|
| `auth.ts` | Auth.js setup: credentials sign-in through the agent, session with the role |
| `proxy.ts` | First access check on every request, and passes `as_of` to the layouts |

### `apps/web/src/app/`: routes

`(app)/` is the signed-in area with the sidebar. Status: **final** = one of the 5 final screens in CLAUDE.md; **v1** = from the follow-up tracker, kept; **parked** = waits until the chain works end to end.

| Route file | Screen or role | Status |
|---|---|---|
| ⭐ [`(app)/page.tsx`](../apps/web/src/app/(app)/page.tsx) | **Today**: the day's delay emails first, then predicted-late lines, with counters, filters, exports and the demo panel | final (screen 1) |
| ⭐ [`(app)/events/[key]/page.tsx`](../apps/web/src/app/(app)/events/[key]/page.tsx) | **Event detail**: summary, supplier card, impact tree, margins, proposal, decision, draft, assistant | final (screens 2 and 5) |
| `(app)/events/actions.ts` | Server actions: record a decision, ask the assistant, log a draft copy / open, reset the demo | final |
| `(app)/orders/page.tsx` | **Orders at risk**: PO line table with filters and a detail sheet | final (screen 3), still on the v1 read model |
| `(app)/orders/[key]/page.tsx` | One PO line on its own page | v1 |
| `(app)/orders/loading.tsx` | Loading skeleton of Orders | v1 |
| `(app)/customers/page.tsx` | **Customer deliveries at risk**: read-only, for sales | final (screen 4), still on the v1 read model |
| `(app)/followups/page.tsx` | Follow-ups: approval queue, or the read-only preview | v1, parked |
| `(app)/followups/actions.ts` | Server actions: approve, edit, reject, undo a follow-up | v1, parked |
| `(app)/followups/loading.tsx` | Loading skeleton | v1, parked |
| `(app)/inbox/page.tsx` | Inbox: supplier threads waiting for our answer | v1, parked |
| `(app)/inbox/loading.tsx` | Loading skeleton | v1, parked |
| `(app)/suppliers/page.tsx` | Suppliers list with late rates | parked (scorecard) |
| `(app)/suppliers/[account]/page.tsx` | One supplier: KPIs, trend, delay reasons | parked (scorecard) |
| `(app)/suppliers/loading.tsx` | Loading skeleton | parked |
| `(app)/settings/page.tsx` | Settings: thresholds (read-only), users, do-not-chase list, holidays and closures, system status | parked, admin only |
| `(app)/settings/assignments/page.tsx` | Which suppliers or buyer codes each buyer sees | in use when scoping is on |
| `(app)/settings/actions.ts` | Server action: save one user's assignments | in use |
| `(app)/dev/ui/page.tsx` | Component gallery, light and dark side by side | dev tool, hidden in production |
| `(app)/forbidden/page.tsx` | "Your role cannot open this page" | shell |
| `(app)/layout.tsx` | The signed-in shell: sidebar, top bar, badges, replay banner | shell |
| `(app)/template.tsx` | Re-mounts each screen for a short entry animation | shell |
| `(app)/loading.tsx`, `(app)/error.tsx` | Default loading skeleton and error card | shell |
| `layout.tsx` | Root HTML layout: language, fonts, theme | shell |
| `globals.css` | Tailwind setup and the design tokens (colours, type scale) | shell |
| `fonts.ts` | Geist fonts, bundled so builds work offline | shell |
| `favicon.ico` | Browser icon | shell |
| `login/page.tsx`, `login/login-form.tsx`, `login/actions.ts` | Sign-in page, its form and the sign-in action | shell |
| `session-ended/route.ts` | Clears the session of a deactivated user, then shows login | shell |
| `api/auth/[...nextauth]/route.ts` | Auth.js endpoints | shell |
| `api/exports/[kind]/route.ts` | CSV / PDF download of the Today list or decision log | final |
| `api/counts/route.ts` | Sidebar badges for a replay date | shell |
| `api/search/route.ts` | Command-palette search (lines, suppliers, items) | shell |
| `api/lines/[key]/route.ts` | One PO line for the detail sheet | v1 |
| `api/emails/[id]/route.ts` | Email text for the PO line timeline expand | v1 |
| `api/suppliers-csv/route.ts` | Supplier KPIs as CSV | parked |

### `apps/web/src/components/`

| Folder | What is in it |
|---|---|
| `events/` | The final screens' parts (below) |
| `data/` | Small display parts shared by all screens |
| `shell/` | Sidebar, top bar, pickers, toggles, shortcuts |
| `table/` | The shared data table and URL filter chips |
| `lines/`, `line-detail/` | Orders at risk: the PO line table and the line detail |
| `customers/` | Customer deliveries table |
| `followups/`, `inbox/`, `suppliers/`, `settings/` | The v1 / parked screens' parts |
| `providers/`, `dev/` | App-wide React providers; the component gallery |
| `ui/` | shadcn/ui primitives |

##### `apps/web/src/components/events/`: Today and the event detail

| File | What it shows |
|---|---|
| `today-list.tsx` | The day's items: emails first, then predicted lines, grouped by urgency, keyboard j/k/Enter |
| `today-counters.tsx` | The day's counts, each one a URL filter (source, urgency, link by hand) |
| `event-badges.tsx` | Source (announced / predicted), urgency, action and link-source tags |
| `impact-tree.tsx` | Level-1 demands of the delayed item, with the higher-level orders under them |
| `decision-panel.tsx` | Accept / Edit / Reject the proposal; one audit entry each |
| `draft-box.tsx` | The supplier draft in IT or EN: show, copy or open in the mail app; never sent |
| `assistant-panel.tsx` | Ask why, what if, which customers; read-only |
| `export-menu.tsx` | CSV / PDF of the day's list and of the decision log |
| `demo-panel.tsx` | Demo mode: replay day, demo cases, reset |
| `replay-day-picker.tsx` | Pick the replay day of Today; keeps it in the URL |

##### `apps/web/src/components/data/`: shared display parts

| File | What it shows |
|---|---|
| `page-intro.tsx` | The sentence and numbers at the top of each screen |
| `panel.tsx` | A titled card section, linkable by anchor |
| `empty-state.tsx` | The "nothing here" block |
| `stat-tile.tsx`, `kpi-tile.tsx` | A labelled number; a metric card with trend and sparkline |
| `state.tsx` | State and tone dots and pills |
| `gap-badge.tsx` | Promise minus need in working days |
| `rel-date.tsx` | A date both relative and absolute, with the superseded one struck through |
| `risk-bar.tsx`, `rate-bar.tsx`, `tick-field.tsx` | Score, share and the slim meter both use |
| `sparkline.tsx` | Tiny trend line |
| `skeletons.tsx` | Loading placeholders in the final layout |

##### `apps/web/src/components/shell/`: the frame around every screen

| File | What it does |
|---|---|
| `app-shell.tsx` | Puts sidebar, top bar and content together |
| `shell-context.tsx` | Shares as_of, today and data facts with the shell parts |
| `sidebar.tsx` | Navigation with badges for the current date |
| `mobile-nav.tsx` | Navigation sheet on small screens |
| `top-bar.tsx` | Top bar: replay date picker, search button, language toggle, mobile menu |
| `as-of-picker.tsx` | Replay date picker, kept in the URL |
| `replay-banner.tsx` | Amber band whenever as_of is not today |
| `use-as-of-href.ts` | Builds links that keep the replay date |
| `command-palette.tsx` | ⌘K search and commands |
| `global-shortcuts.tsx` | Keyboard shortcuts (g t, g r, /) |
| `language-toggle.tsx`, `theme-toggle.tsx` | IT / EN and light / dark switches |

##### `apps/web/src/components/table/`

| File | What it does |
|---|---|
| `data-table.tsx` | The shared table: sticky header, virtual rows, j/k/Enter |
| `table-features.ts` | Column options shared by every table |
| `filter-chips.tsx` | URL-backed filter chips and saved views |

##### `apps/web/src/components/`: lines/ and line-detail/, Orders at risk

| File | What it does |
|---|---|
| `lines/lines-table.tsx` | The PO line table |
| `lines/line-columns.tsx` | Its columns and sort rules |
| `lines/line-row-actions.tsx` | Row actions on hover |
| `line-detail/line-sheet.tsx` | Side sheet opened by `?line=`; fetches that one line |
| `line-detail/detail-sheet.tsx` | The right-side sheet frame |
| `line-detail/line-detail-view.tsx` | The line detail body (sheet and full page) |
| `line-detail/promise-chart.tsx` | Chart of need date, promises and slips |
| `line-detail/carbon-stack.tsx` | Earlier promises shown as carbon copies |
| `line-detail/timeline-feed.tsx` | ERP and email events of the line, email text on expand |
| `line-detail/line-actions.tsx` | Snooze / do-not-chase previews (local only) |

##### `apps/web/src/components/`: the other folders

| File | What it does |
|---|---|
| `customers/customer-deliveries-table.tsx` | Customer deliveries at risk table |
| `followups/followups-board.tsx` | v1 approval queue with undo |
| `followups/draft-card.tsx` | v1 one draft in the queue |
| `followups/composer.tsx` | v1 draft editor with the facts that must stay |
| `followups/draft-list.ts` | v1 list helpers for remove / undo |
| `followups/reject-dialog.tsx` | v1 reject with a reason |
| `inbox/inbox-list.tsx` | v1 inbox list |
| `suppliers/suppliers-table.tsx` | Suppliers table |
| `suppliers/trend-chart.tsx` | Weekly late-rate chart |
| `suppliers/reasons-bars.tsx` | Delay reasons as bars |
| `settings/assignments-table.tsx` | One row per user with supplier / buyer-code pickers |
| `settings/multi-select.tsx` | Searchable multi-select |
| `settings/thresholds-form.tsx` | Trigger thresholds (read-only) |
| `providers/app-providers.tsx` | Language, theme and tooltip providers around the app |
| `dev/gallery-client.tsx` | Client parts of the component gallery |

##### `apps/web/src/components/ui/`: shadcn/ui primitives

As generated by shadcn, not edited by hand: `badge.tsx`, `button.tsx`, `calendar.tsx`, `card.tsx`, `checkbox.tsx`, `command.tsx`, `dialog.tsx`, `dropdown-menu.tsx`, `input-group.tsx`, `input.tsx`, `label.tsx`, `popover.tsx`, `sheet.tsx`, `skeleton.tsx`, `table.tsx`, `textarea.tsx`, `tooltip.tsx`.

### `apps/web/src/lib/`

| File | What it does |
|---|---|
| `api/client.ts` | Every call to the agent API, server-side, parsed with zod |
| `api/config.ts` | The agent URL and internal token (server env only) |
| `api/events.ts` | zod schemas of the impact-events API |
| `api/schemas.ts` | zod schemas of the v1 read API |
| `api/cached.ts` | Per-request dedupe of agent calls |
| `api/user-header.ts` | Sends the signed-in user's id to the agent |
| `session.ts` | `requireUser` / `requireAccess`: every page's guard, with the role fresh from the agent |
| `access.ts` | Route guard rules used by the proxy (pure) |
| `agent.ts` | Credential check and active-user fetch against the agent |
| `roles.ts` | Role names of both role models and their labels |
| `nav.ts` | Sidebar order per role |
| `events.ts` | Helpers for Today and the event detail: filters, grouping, labels, keys |
| `assistant.ts` | Helpers of the assistant panel |
| `drafts.ts` | Draft helpers: language, copy text, mailto link |
| `exports.ts` | Export links and query checks |
| `demo.ts` | Demo helpers: replay window, case links |
| `asof.ts` | Today in Italy, and the as_of URL rules |
| `request-context.ts` | as_of of this request, validated |
| `url-state.ts` | URL updates without a server round trip |
| `filters.ts` | Whitelist parsing of the Orders-at-risk URL filters |
| `format.ts` | Every date and number shown in the UI (Italian or English format) |
| `workdays.ts` | Italian working days, mirroring `agent/workdays.py` |
| `state.ts`, `state-order.ts` | PO line state labels, tones, and their sort order |
| `line-actions.ts` | Generic v1 follow-up text for a line |
| `shortcuts.ts` | Key-sequence matcher for the shortcuts |
| `use-reduced-motion.ts` | Respects the reduced-motion setting |
| `fixtures.ts` | Invented data for the gallery and unit tests |
| `utils.ts` | `cn()` class-name helper |
| `i18n/config.ts`, `i18n/server.ts`, `i18n/client.tsx` | UI language: Italian default, cookie toggle, server and client access |
| `i18n/translate.ts` | `t()` lookup with placeholders |
| `i18n/en.ts`, `i18n/it.ts` | The English and Italian dictionaries (same keys, tested) |
| `i18n/day-picker.ts` | Calendar locale |
| `i18n/messages/` | Message files per area: `common`, `events`, `orders`, `customers`, `followups`, `inbox`, `suppliers`, `settings`, `shell`, `table`, `dev` |

### `apps/web/e2e/`: Playwright, synthetic data

| File | What it checks |
|---|---|
| `global-setup.ts` | Fresh DB, one user per role, an engine run so the queue has drafts |
| `helpers.ts`, `lang.ts`, `users.ts` | Replay date, English-language cookie, test users per role model |
| `auth.spec.ts` | Login, wrong password, role blocks, sign-out, deactivation |
| `events.spec.ts` | Today ranking and counters, keyboard, event detail, decision logged |
| `screens.spec.ts` | Every screen on the replay date, including v1 screens |
| `approvals.spec.ts` | v1: edit, approve, audit; controller cannot approve |
| `exports.spec.ts` | CSV and PDF downloads and their checks |
| `demo.spec.ts` | Demo replay, cases, decision and reset |
| `i18n.spec.ts` | Italian by default, English toggle |
| `scoping.spec.ts` | Second pass (v2 roles, scoping on): assignments, buyer view, sales read-only |
| `a11y.spec.ts` | axe WCAG A/AA checks |
| `console.spec.ts` | No console errors on Today and the event detail |
| `perf.spec.ts` | Today load time on the real-scale package (`make bench-web`) |
| `screenshots.spec.ts` | `make screenshots`, IT or EN |

### `apps/web/tests/unit/`: Vitest

| File | What it checks |
|---|---|
| `setup.ts`, `server-only-stub.ts` | Test setup; stub for server-only imports |
| `events.test.ts` | Today and event helpers: labels, filters, grouping, impact tree, schemas |
| `reliability-reason.test.ts` | Supplier reliability chip, one-line reason, T2 note, email text schema |
| `drafts.test.ts` | Draft helpers and mailto link |
| `exports.test.ts` | Export ranges and query checks |
| `demo.test.ts` | Demo window, links, roles |
| `assistant.test.ts` | Assistant panel helpers |
| `access.test.ts` | Route guard and safe redirects |
| `page-guards.test.ts` | Every app page calls its guard |
| `roles-nav.test.ts` | Roles, nav per role, page titles |
| `agent.test.ts` | Credential check and active-user fetch |
| `security-headers.test.ts` | Security headers on every path |
| `counts-schema.test.ts` | `/counts` response parsing |
| `asof-state-shortcuts.test.ts` | as_of rules, state labels, shortcuts, URL filters |
| `format-workdays.test.ts` | Date and number formats, Italian working days |
| `i18n.test.tsx` | Both dictionaries have the same keys and placeholders |
| `tokens-contrast.test.ts` | Design tokens reach WCAG AA contrast |
| `fixtures-components.test.tsx` | Fixtures parse; display components render |
| `carbon-stack.test.tsx` | Carbon-copy promise stack |
| `use-reduced-motion.test.tsx` | Reduced-motion hook |

---

## infra/, config/, evals/, pipeline/, results/

### `infra/`

| File | What it is |
|---|---|
| [`docker/compose.yaml`](../infra/docker/compose.yaml) | The full stack: Postgres, migrations, agent API, web |
| [`docker/README.md`](../infra/docker/README.md) | How to run the stack on another laptop |
| `postgres/01-test-db.sql` | Creates the separate `innova_test` database for pytest |

### `config/`

| File | What it is |
|---|---|
| `nightly.example.yaml` | Example config of the nightly jobs: copy to a private path and fill in |

### `evals/`

| File | What it is |
|---|---|
| `delay_cases.jsonl` | The 20 synthetic delay cases with expected action, counts and tool order (`make eval-cases`) |
| `assistant_tools.jsonl` | Assistant questions with the tools and answer kind expected (`make eval-assistant`) |

### `pipeline/`

| File | What it is |
|---|---|
| `export_results.py` | Rebuilds `results/` from the real analytics store, read-only, aggregates only; runs on silver |

### `results/`: aggregates from real data (team only)

Described by file only; open the files for the numbers.

| File | Aggregate it holds |
|---|---|
| [`README.md`](../results/README.md) | What each file is and the definitions used |
| `supplier_scorecard.csv` | Per supplier account: lines, lateness shares, days late, lead times |
| `supplier_item_leadtimes.csv` | Per supplier × item pair: planned vs actual lead time |
| `supplier_group_summary.csv` | The scorecard rolled up by supplier group |
| `po_lateness_by_month.csv` | PO lines by order month: share late, median days late |
| `customer_lateness_by_month.csv` | Customer lines by order month: on time vs requested and confirmed |
| `po_data_issues.csv` | Counts of PO entry problems by kind |
| `impact_chain_summary.csv` | Production orders with or without a late component: share of late production and customers |
| `email_link_coverage.csv` | Emails linked to POs, by linking method and confidence |
| `email_signals_vs_lateness.csv` | PO lines by email signal vs lateness |
| `llm_event_mix.csv` | Event types the local LLM read in supplier emails |
| `llm_reason_mix_change_emails.csv` | Stated reasons on emails that change the plan |
| `model_metrics.json` | Test metrics of the late-delivery model |
| `model_importance_order_time.csv`, `model_importance_order_time_supplier_id.csv`, `model_importance_with_emails.csv` | Feature importance of three model variants |

---

## `docs/`

Index: [docs/README.md](README.md).

| File | What it is |
|---|---|
| [`README.md`](README.md) | The docs index |
| ⭐ [`team-guide.md`](team-guide.md) | Every step from email to decision: input, code, output, command; plus the team checklist |
| ⭐ [`architecture.md`](architecture.md) | System diagram and the file, test and command per pipeline step; the v1 parts |
| `repo-map.md` | This page |
| [`handoff-2026-10-30.md`](handoff-2026-10-30.md) | Latest handoff from silver: data rules and the reference engine; wins over older docs |
| [`agent-plan.md`](agent-plan.md) | The approved build plan: engine, tools, pipelines, dashboard, assistant |
| [`phase0-plan.md`](phase0-plan.md) | How the reference engine was ported and checked for parity |
| [`spec.md`](spec.md) | Original v1 spec: domain rules (states, triggers, guards, drafting) |
| [`data-contract.md`](data-contract.md) | The tables the app imports: Part A from silver, Part B app rules |
| [`contract_v3_schema.md`](contract_v3_schema.md) | Column list of the contract, generated from code |
| [`data-dictionary.md`](data-dictionary.md) | The real export layout (BOM, delay events, Cyberplan, links) |
| [`ui-api-contract.md`](ui-api-contract.md) | Every endpoint the web calls |
| [`decisions.md`](decisions.md) | Every non-obvious choice, dated |
| [`progress.md`](progress.md) | What was done when |
| [`parity-kit.md`](parity-kit.md) | Running the engine on silver and comparing with the reference |
| [`nightly.md`](nightly.md) | The three nightly jobs, their config and tests |
| [`demo.md`](demo.md) | Demo mode, including real data on silver |
| [`perf.md`](perf.md) | Performance bench and results |
| [`label-score.md`](label-score.md) | Scoring the hand-labelled email sample |
| [`evidence-sims.md`](evidence-sims.md) | Replay, workload, what-if and value simulations |
| [`ui-design-brief.md`](ui-design-brief.md) | The UI brief: screens and working rules |
| `ui-guide/Supplier-Followup-UI-Guide.pdf` | The UI guide as a PDF |
| [`deploy/innova-onprem.md`](deploy/innova-onprem.md) | Running the app on Innova's server (for IT) |
| `post-parity/open-qty.md` | Fix: other open PO lines supply their open qty |
| `post-parity/prodlt-hindsight.md` | Fix: production lead time without hindsight |
| `post-parity/time-terms.md` | Step: customer margin with the time terms (T2), silver re-run commands |
| [`presentation/README.md`](presentation/README.md) | Presentation kit: picture, screenshots, 3-minute demo path |
| `presentation/architecture.svg` | The architecture picture |

**Folders described as a whole:**
- [`archive/`](archive/): superseded docs (old handoff, old engine plan, the v1 backtest report, the overnight report, an early contract draft) and an old screenshot set. History only.
- [`screenshots/`](screenshots/): the presentation screenshots in English and Italian (`make screenshots`), synthetic data.
- `docs/silver/`: exports from the silver Mac exactly as received. It is git-ignored (it holds real IDs), so it exists only on the machines that received an export. Never edit it.

---

## .claude/ and .impeccable/: tool folders

These are not app code. You can ignore them unless you work on the UI design.

- [`.claude/skills/impeccable/`](../.claude/skills/impeccable/): a Claude Code **skill** (version 4.8) for UI design work: shaping, critique, audit, polish, accessibility and so on. `.claude/skills/impeccable/SKILL.md` is its entry point; `.claude/skills/impeccable/reference/` holds one guide per command (adapt, audit, polish, typeset and others), and `.claude/skills/impeccable/scripts/` holds its launcher, browser scripts for live mode and a font index. Claude Code loads it when asked for design work in this repo.
- [`.impeccable/`](../.impeccable/): the working files that skill wrote for this app. `.impeccable/brief-body.md` and `.impeccable/surfaces/apps-web.md` hold the design direction of `apps/web/` (standard shadcn at Vercel-dashboard polish). `.impeccable/mocks/decision/` holds the candidate visual directions as HTML mock-ups and `.impeccable/mocks/decision/payload.json`; the team picked `.impeccable/mocks/decision/canon.html`, the standard look that [DESIGN.md](../DESIGN.md) now describes.
