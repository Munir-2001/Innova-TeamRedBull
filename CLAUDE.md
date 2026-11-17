# CLAUDE.md — Innova Supplier Follow-up (project memory for the coding agent)

This repo is an internal web app for the material-planning team of Innova, an Italian HVAC / heat-pump manufacturer. It answers one question for a buyer or MRP controller:

> *"A supplier announced a delay. Does it hurt anyone, whom, by how much, and what should I do?"*

Until **15 Dec 2026** (final event), everything serves that question:
- the **impact engine** computes the answer
- the **backtest** proves it on 2024–2025 history
- the **UI** shows it

Anything else waits.

**Docs (read before working)**

The pipeline code is in `steps/` (one importable package per box of the process diagram: `steps/s01_email_in` … `s10_planner_decides`, plus `steps/shared`); the app is in `system/` (agent API and tools, web, infra, config, evals, silver). `archive/` holds retired material: never build, lint, test or import from it. Entry docs: `README.md`, `steps/` (the ten boxes of the process diagram), `docs/follow-one-email.md`, `docs/system-map.md`, `docs/file-index.md`, `CONTRIBUTING.md`; everything deeper is in `docs/reference/`.

| Doc | What |
|---|---|
| `docs/reference/handoff-2026-10-30.md` | Latest status: data rules (§2) and **the reference engine (§3)**. Wins over everything older |
| `docs/reference/agent-plan.md` | The approved build plan: Phase 0 reference-engine port, tools, pipelines, dashboard, assistant; with the answers of 30 Oct |
| `docs/silver/2026-10-30/pipeline/build_supply_demand_links.py`, `build_impact_v0.py` | **The reference engine is this code, not a description.** Port it; Phase 0 parity = the same outputs on silver's 816 real events |
| `archive/docs/handoff-2026-10-29.md`, `archive/docs/impact-engine-plan.md` | Earlier handoff and the plan (v1, 29 Oct): structure and timeline still useful, details superseded by the 30 Oct handoff |
| `docs/reference/data-contract.md` | The tables the app imports. Part A is generated on the silver Mac and authoritative; Part B holds the app-side rules (replay, validation, missing tables) |
| `docs/silver/<date>/` | Exports from the silver Mac exactly as received: CLAUDE-silver.md, project-state.md, handoff, contract, dictionary. **Never edit them**; on a new export, add a new dated folder and refresh the working docs (see `docs/silver/README.md`) |
| `docs/reference/spec.md` | The original v1 spec (26 Oct). Its domain rules (states, triggers, guards, drafting) still hold; its scope and screens are narrowed by the plan |
| `docs/reference/data-dictionary.md` | The real export layout (silver copy; §8 BOM, §9 delay events, §10 Cyberplan, §11 supply-demand links, §12 relink v2, §13 impact v0) |
| `docs/reference/decisions.md` | Decisions log |
| `docs/reference/progress.md` | Progress and demo notes |

## Machines and data (updated 16 Nov 2026: live data)

The NDA with Innova is signed (16 Nov 2026) and Innova has given permission to work on the live data, including with cloud LLMs. The work runs on **live data**. It replaces the 11 Nov rule's "real data only in `~/InnovaData/`" and "no cloud APIs" (see `docs/reference/decisions.md`).

| | Data machine (silver Mac, later Innova's server) | Team laptops covered by the NDA | Tests and CI |
|---|---|---|---|
| Data | live Innova data in **local files** under `DATA_DIR`: the contract package (parquet), the analytics / extraction / LLM DuckDB files, the mailbox file | a local copy of the live package, under `REAL_DATA_ROOT` (default `~/InnovaData`) | generated test fixtures only |
| Work | nightly: export, LLM extraction, linking, delay events, scoring; the backtest | the app: engine, API, UI, agents, on the live package | `make test`, the GitHub Actions jobs |
| Profile | `.env`: `MACHINE=silver` (`make env PROFILE=silver DATA_DIR=…`) | `profiles/local.yaml` (git-ignored, from `profiles/local.example.yaml`): `MACHINE=local`, `DATA_DIR` under `REAL_DATA_ROOT` | `MACHINE=laptop` (default when unset), `LLM_PROVIDER=fake` |
| Lock (`innova_agent/machine.py`) | opens everything | opens live data only when its resolved path (symlinks followed) is under `REAL_DATA_ROOT` and outside the repo | opens only the generated test fixtures |

- **The software always reads the data from the local DB files** under `DATA_DIR` (parquet + DuckDB), read-only. Nothing is fetched from a shared drive or a remote database at run time, and code never hard-codes a data path.
- **Real files never go into git**: not this repo, not its tests, fixtures, logs, docs or commits, and not any other repo (prototypes included). Docs hold aggregates only (counts, percentages). Never point `DATA_DIR` inside the repo.
- **Never print real values** in output, logs, tests, commits, issues and PRs: counts, column names and formats only. No rows, no item / order / supplier / customer codes, no names, no email text or addresses.
- **Share the live package only between people covered by the NDA**, outside git.
- **Guard:** `make hooks` once per clone. The pre-commit hook and CI run `system/agent/scripts/check_no_real_data.py`: it blocks data files outside `tests/fixtures/` and `results/`, `/Users/…` paths, 8-digit accounts, order codes, non-example email addresses and `FORNITORE_`/`CLIENTE_` tokens. Invented codes go in `system/agent/scripts/synthetic_codes.txt`.
- `make check` (whereami + contract-check), `make dev` and `make nightly` read `profiles/local.yaml` when it exists. Tests, lint, seeds and impact runs never do: every test starts on `MACHINE=laptop`.
- The data machine runs long Ollama jobs. Never plan tests that need the local LLM on two machines at once.

## Hard rules

**Data and privacy**
- Live data is read only from the local DB files under `DATA_DIR`, opened read-only. Never commit `.duckdb`, `.parquet`, `.mbox`, `.pdf`, `.eml` or `.csv` files from Innova (the guard blocks them), and never copy real rows into the repo.
- **Cloud LLMs are allowed** for the LLM steps (extraction, analysis, drafting) under the signed NDA: Anthropic Claude (Haiku) and Google Gemini. Only through the provider interface, only when the consent setting holds the NDA reference, with the API key in `.env` only (never committed, never logged). **Until the consent guard is merged (#52), no cloud call is made, by code or by hand.** No other cloud services, no telemetry.
- What is sent to a cloud LLM is the minimum the step needs; logs keep counts and hashes, never prompt or reply text.
- Supplier, customer and people's names are personal or commercial data: show them in the app, never put them in output, logs, tests, test snapshots, commits, issues or PRs. The same holds for item, order, supplier and customer codes, email text and addresses: report counts, column names and formats only.
- The tool never writes to the ERP or Cyberplan.

**Dates**
- The tool never runs its own MRP for live use and **never modifies MRP delivery/need dates**. Supplier promises and proposals are stored in our own tables.
- On history, our computed dates are **"our estimate"** and always labelled as such.
- In live use, Innova's MRP (Cyberplan) proposal is shown next to our estimate. The two numbers are never mixed.

**Approval and audit**
- No email is sent without human approval.
- All sends, approvals and state changes go to an append-only audit log.
- When the email → PO link confidence is low, the app shows the impact but marks it, and never drafts an email without a planner check.

**Deterministic decisions**
- Deterministic code decides states, triggers, impact, allocation, proposals and priority, with **table-driven unit tests**.
- The LLM only extracts structured fields and drafts text, behind the provider interface. Tests use the fake provider.

**Replay**
- Every view and every engine function takes an `as_of` date and uses only data known by then: emails sent before it, receipts before it, risk scores from the as_of model.
- Never use end-state-only fields in replay: the current due date, date-changed flags, `prod_customer_chain` lateness columns.

## The chain (impact engine, `steps/`: one package per box of the process diagram)

**Port the reference engine first (Phase 0).** The reference is `build_supply_demand_links.py` and `build_impact_v0.py` (see `docs/reference/handoff-2026-10-30.md` §3). Reproduce it exactly, with table-driven tests on generated test fixtures, before any agent or UI work. Improvements (stock, T terms) come after parity, each as a separate step with its own tests.

**Stable dates only.** These export dates are FINAL values that move with the order: component need dates, production launch dates, customer confirmed/due dates, and the PO current date `d_due`. The engine never reads them. Instead it uses:
- **production order planned completion** = `d_original` (the Cyberplan due date at creation)
- **need date** = planned completion − 1 day
- **customer due** = `d_original`, else requested
- **PO line**: original promise `d_original`

The generated test fixtures carry both planned and final dates, so a test catches a mistake.

**Reference engine (per event, as of the email date, stock = 0 / unknown):**
1. **Supply** for the item: other open PO lines at their original date, plus the delayed line at its new date.
   - ship date + 3 days
   - partial split = two arrivals
   - `risk` mode adds the supplier's p80 re-slip, known as of the email date; `announced` mode does not
2. **Allocation.** Level-1 demands (production-order components + BOM demand), sorted by need date, receive supply in arrival order. Cover date = the first date cumulative supply ≥ cumulative demand.
3. **Baseline.** The same allocation with the delayed line on its original date. `delay_days` = the **extra** days short caused by the delay. Only the extra counts: common parts feed hundreds of orders.
4. **Production.**
   - New completion = planned completion + `delay_days`.
   - Higher levels: a parent order needing the child's item is late by how much the child's new completion passes its need date (minus the baseline).
5. **Customer slack** = due − new completion (BOM demand: due − `delay_days`). Slack < 0 means late.
6. **Proposal.** Values as in silver's output:
   - no demand hit → `accept`
   - customers late, and a partial quantity (demands before the new date) is smaller than the delayed qty → `ask_partial` (qty, by date)
   - customers late → `chase_and_reconfirm_customers`
   - otherwise → `chase`

   **Priority** = (1 + customer lines late) × (1 + max delay days) / days to the earliest hit need.

   **Urgency** High / Medium / Low comes from the 30 Oct note: High = a customer is late and no cover; Medium = production is hit but customers are OK, or the supplier score is poor; Low = covered / no demand. It is shown in the UI; Innova sets the thresholds.

**Customer link priority:**
1. Cyberplan pegging exported on or before as_of (no hindsight)
2. as-built link
3. BOM, for orders not yet released (phantom S = explode through, N = issued as an item)

**Margin.** In Phase 0, margin = the reference slack (customer original date vs production original date, **no T terms**). The T terms (arrival → production end, production end → shipment, per product family) come after parity: silver ships them as a small contract table, and the app only reads it.

**Outputs.** `impact_links` and `impact_events`, with exactly the shapes in `docs/reference/data-contract.md` Part A. **These are the only tables the UI reads for impact.**

**Invariants**, checked on every run:
- short qty is never negative
- allocated qty never exceeds supply
- slack recomputes from its parts
- nothing after as_of is read
- no final-value date is used

**Required test cases:**
- the fan-out (1 supplier → 3 components → 4 production orders → 4 customers)
- a common part feeding many orders (extra shortage vs baseline)
- partial split
- ship vs arrival date
- announced vs risk mode
- pegging before vs after as_of
- as-built vs BOM demand
- shared / phantom BOM
- two POs for one item
- final-vs-planned dates
- stock unknown

## Data rules (the generator and the importer follow these)

**Input status on the silver Mac (30 Oct)**
- Built:
  - email → PO links v2
  - delay_events on v2 links (816 events on 665 PO lines; `event_scope` line/order; `match_confidence` high/medium; use `qty_used` and `new_date`)
  - supply_demand_links and impact v0 (reference engine), back-tested
  - BOM (artico / distbas / movdis)
  - Cyberplan history: `mrp_pegging` = ORDER_NEW_HIS, `mrp_moves` = ORDER_MOD_HIS
  - supplier_item_leadtimes
- Not yet available: stock (Innova), T terms table, as_of risk scores export.

**Keys and codes**
- PO line key `(a, s, n, r)`. The production order and the customer line use the same four-part key.
- `order_code` (`O` + year + 8 digits + ` /` + line; `H…` production, `R…` customer) is display-only.
- Always compare codes with `upper(trim())`.
- Supplier accounts have 8 digits and customer accounts 7 (VARCHAR). The supplier group is the first 4 digits of the supplier account.
- Accounts that are intermediaries or forwarders send mail about other suppliers' POs (do-not-chase).

**BOM**
- Always go item → BOM, never BOM → item: `artico.ar_coddb → distbas.db_coddb → movdis.md_coddb`, child = `movdis.md_codfigli`. Several items can share one BOM.
- BOM lines are valid when `md_dtinval ≤ date < md_dtfival`.
- Phantom rule: `distbas.db_fantasma = 'S'` → explode through to the children. `'N'` → the sub-assembly itself is issued.

**Cyberplan (MRP)**
- `ERPDOC` = PO number (`O…`, no line) or production order (`H…`, no line). `CORDER` = customer order line.
- The `_HIS` views are daily action messages, not plan snapshots. `ORDER_NEW_HIS` gives the pegging (source `mrp`). `ORDER_MOD_HIS` is only a backtest comparison point ("what the MRP proposed").

**Units and dates**
- Convert BOM and PO units before comparing quantities. Flag the lines where no conversion exists.
- Need date comes from a setting (field name), default `d_original`. Silver verified that `d_original` equals the Cyberplan due date at creation, so it is the MRP need date at creation time. Later MRP changes are not in the export; keep the setting so the field can switch.
- Dates are dates (no times) in business logic.
- Working days use the Italian calendar plus per-supplier closures.

## Users and roles
- Roles: `buyer`, `mrp_controller` (the "Are all PO ok?" loop, they act), `sales` (read-only, customer impact), `admin`.
- Planners will see only their suppliers (probably `artico.ar_codappr`, to confirm). The admin assigns them.
- **The role rename, per-planner scoping and the Gmail connection are in the 15 Dec scope but come last, after the chain works.** The code still has planner / controller / admin.

## UI
Rule: if an element does not show an engine output or lead to a planner decision, remove it.

**Final screens:**
1. Today: one row or card per delay email of the day, sorted by urgency/priority, with proposal and accept/edit/reject
2. Delay event detail: event summary, impact tree with source badges, slack per customer line, proposal and draft
3. Orders at risk: default sort is priority
4. Customer deliveries at risk: reverse direction, read-only for sales
5. Assistant panel on the event: rule-based "why / what if / which customers" from the tools, plus the LLM loop (max 6 tool calls, numbers validated against tool results, fallback). If time runs short, cut the LLM loop, never the panel

**Retired on 4 Nov 2026** (moved to `archive/parked/`): Inbox, Follow-ups, the Suppliers pages, the `/dev/ui` gallery.

**Parked until the chain works end to end:** settings beyond trigger thresholds, user management, Gmail.

**Style:** standard shadcn/ui (Vercel-style neutral, Geist). No bespoke themed looks.

## Stack
- **`system/web`:** Next.js (App Router, TypeScript strict), Tailwind + shadcn/ui, TanStack Table, Recharts, Auth.js. Route handlers and server actions only for UI concerns.
- **`system/agent`:** Python 3.12, FastAPI, SQLAlchemy, Alembic, Pydantic, httpx, DuckDB for reading the analytics store, LLM provider interface (Ollama or fake).
- **Storage:**
  - Postgres 16 = operational DB (users, planner assignments, the append-only audit log of decisions)
  - DuckDB/Parquet in `DATA_DIR` = read-only input
- **Docker:** `system/infra/docker/compose.yaml`; the root `docker-compose.yml` includes it.
- **Makefile:** `dev`, `test`, `seed-synthetic` (generates the test fixtures), `import`, `impact-run`, `nightly` (`make help` lists all).
- **Tests:** pytest (agent), Vitest + Playwright (web). `make test` must pass before any task is done.

## Conventions
- **Domain language** in code and UI:
  - PO line, supplier account, item
  - MRP need date (`need_date`), supplier promise (`promised_date`, with history)
  - delay event, demand, cover, allocation, slack, proposal
  - follow-up, draft, approval
- **Small commits per task**, conventional commits.
- **Docs:** update `docs/reference/progress.md` and `docs/reference/decisions.md` with every non-obvious choice.
- **Conflicts:** stop and ask when a task conflicts with the plan or the spec.

## Autonomous / overnight mode
When the user says "overnight" or is away:

**Working**
- **Don't stop to ask.** When something is ambiguous, pick the most conservative option, write the assumption to `docs/reference/decisions.md` (date, question, choice, why) and continue.
- **Small, verifiable steps.** Run the relevant tests after each step and `make test` at the end of each task. Never leave the repo with failing tests: fix or revert.
- **When blocked:** if a step is still blocked after ~30 minutes of attempts, record it and move to the next independent step. Never fake a passing test.

**Git**
- Commit locally after each green step, on a working branch.
- Never push, never change git remotes, never force anything, never merge to `main`.

**Allowed:** edit files in this repo; run make/pnpm/uv/docker compose for this project; install packages that are clearly needed (record them).

**Forbidden:**
- writing anything under `$DATA_DIR`, which is READ-ONLY
- deleting or moving files outside this repo
- network calls other than package registries, Docker images and the configured LLM API
- sending any email (SMTP/Gmail/Graph stay unimplemented or disabled)
- running Ollama unless the GPU is free, or any cloud LLM run the task does not name

**No Ollama** unless the user explicitly says the GPU is free. Build everything LLM-dependent behind the provider interface, test it with the fake provider, and mark real-LLM checks "to run in the morning".

**Personal data (live data included):** never print, log, snapshot or commit real email bodies, subjects, senders, or supplier, customer or people's names, nor item / order / supplier / customer codes. Never read live data into the repo; report counts, column names and formats only.

**Reporting:** keep `docs/reference/progress.md` updated. At the end, write `docs/overnight-report.md (move the previous one to archive/docs/)`: per task, done or not, test results, decisions and assumptions, problems, and what to check in the morning. Short and plain.
