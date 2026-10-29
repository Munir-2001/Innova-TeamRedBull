# CLAUDE.md — Innova Supplier Follow-up (project memory for the coding agent)

This repo is an internal web app for the material-planning team of Innova, an Italian HVAC / heat-pump manufacturer. It answers one question for a buyer or MRP controller:

> *"A supplier announced a delay. Does it hurt anyone, whom, by how much, and what should I do?"*

Until **15 Dec 2026** (final event), everything serves that question:
- the **impact engine** computes the answer
- the **backtest** proves it on 2024–2025 history
- the **UI** shows it

Anything else waits.

**Docs (read before working)**

| Doc | What |
|---|---|
| `docs/impact-engine-plan.md` | The plan (v1, 29 Oct). Chain, engine steps, backtest, UI, timeline |
| `docs/handoff-2026-10-29.md` | Latest status and changes to the plan. **Wins over the plan where they differ** |
| `docs/data-contract.md` | The tables the app imports. Part A is generated on the silver Mac and authoritative; Part B holds the app-side rules (replay, validation, missing tables) |
| `docs/silver/<date>/` | Exports from the silver Mac exactly as received: CLAUDE-silver.md, project-state.md, handoff, contract, dictionary. **Never edit them**; on a new export, add a new dated folder and refresh the working docs (see `docs/silver/README.md`) |
| `docs/spec.md` | The original v1 spec (26 Oct). Its domain rules (states, triggers, guards, drafting) still hold; its scope and screens are narrowed by the plan |
| `docs/data-dictionary.md` | The real export layout (silver copy; includes §8 BOM, §9 delay events, §10 Cyberplan) |
| `docs/decisions.md` | Decisions log |
| `docs/progress.md` | Progress and demo notes |

## Two machines

| | Silver Mac | Black laptop (this repo) |
|---|---|---|
| Data | real Innova data, read-only originals | **synthetic data only** |
| Work | email extraction (local LLM), delay_events, supply_demand_links, BOM / Cyberplan exports, risk model, backtest on real history | the app: synthetic generator, importer, impact engine, UI |
| Shares | schemas and value ranges, never rows | code |

- The silver Mac shares only schemas and value ranges (`docs/silver/`). Ask Munir for a new silver export when the contract must change.
- Real data never enters this repo, its tests, fixtures, logs or commits.
- The engine code written here is run on real history on the silver Mac.
- A local-only real-data replay on this laptop is planned for the week of 30 Nov. Until then, develop and test on synthetic data.

## Hard rules

**Data and privacy**
- Runs fully on-prem / on a laptop: no cloud services, no external APIs, no telemetry.
- Real data lives outside the repo (env `DATA_DIR`). The repo contains only synthetic fixtures. Never commit `.duckdb`, `.parquet`, `.mbox` or `.csv` files from Innova.
- Supplier, customer and people's names are personal or commercial data: show them in the app, never put them in logs, test snapshots or commit messages.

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

## The chain (impact engine, `services/agent`)

**Steps.** Pure functions, all as_of-aware:

1. **Resolve the event** to PO lines (the exact line, or all open lines of the order for the named items). New expected arrival:
   - `arrival` date: the new date
   - `ship` date: new date + typical ship-to-arrival days
   - nothing yet: promised date + measured lead time p80 per supplier × item (ERP `ar_ggrior` is 0 everywhere, so it is unusable)
   - partial split: two arrivals (qty now at date now, the rest at date later)
2. **Demand.**
   - Open production-order component lines for the item, with need date ≥ as_of (`as_built`).
   - For customer lines with no production order yet: explode the item's BOM valid on the due date, then offset by the usual production lead time (`bom`).
   - MRP pegging production order → customer line (`mrp`).
3. **Cover.** Stock estimate + other open PO lines for the item arriving earlier, plus partial receipts from their receipt date. **Stock is unknown for now:** count it as zero and flag the result `stock_unknown` (worst case).
4. **Allocate** by need date, earliest first. The shortage falls on the latest needs. Record short qty and days short per demand.
5. **Production.** New start = max(planned start, latest arrival of the short components). New completion = new start + planned duration. Delay = new completion − planned end. Note: in the export, `d_plan_start = d_plan_end` (duration 0). The engine therefore uses planned start = earliest component `d_needed` and planned end = the production order's `d_original` (decision 29 Oct). Production capacity is out of scope. Subcontracted orders get the same logic plus a flag.
6. **Customers.** Expected ship = new completion + usual completion-to-ship days. Slack = due (confirmed, else requested) − expected ship. Negative slack = the customer will be late.
7. **KPIs per event:**
   - components, PO lines, production orders, customer lines and customers affected
   - short qty
   - earliest customer due date hit
   - worst slack
8. **Proposal**, rules in order, each with a one-sentence reason:
   1. covered → accept the new date
   2. a partial quantity by the earliest need would cover the negative-slack demands → ask for a partial (qty, date)
   3. slack still negative even with a partial → re-confirm the customer date and chase
   4. otherwise → chase / expedite

   The planner decides.
9. **Priority** = risk × impact × urgency:
   - risk = 1 when the supplier announced the delay, otherwise the model score
   - impact = from the KPIs
   - urgency = from the days to the earliest need

**Outputs.** `impact_events` (one per event × as_of: KPIs, proposal, reason, priority, flags) and `impact_links` (one per event × affected demand, with source `as_built` / `bom` / `mrp` and confidence). **These are the only tables the UI reads for impact.** A better source later changes rows, not screens.

**Invariants**, checked on every run:
- short qty is never negative
- allocated qty never exceeds what is available
- slack recomputes from its parts
- as_of never sees later data

**Required test cases:**
- the fan-out (1 supplier → 3 components → 4 production orders → 4 customers)
- stock covers
- stock unknown
- partial split
- ship vs arrival date
- shared BOM
- phantom BOM
- two POs for one item
- low-confidence link
- missing unit conversion

## Data rules (the generator and the importer follow these)

**Input status on the silver Mac (29 Oct)**
- Built:
  - delay_events v3 (784 events on 635 PO lines; `event_scope` line/order; `match_confidence` high/medium; use `qty_used` and `new_date`)
  - BOM (artico / distbas / movdis)
  - Cyberplan history: `mrp_pegging` = ORDER_NEW_HIS, `mrp_moves` = ORDER_MOD_HIS
  - supplier_item_leadtimes
- Not yet available: supply_demand_links (silver's next step, so the app derives as_built links for now), stock (Innova), as_of risk scores export.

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

**Final four screens:**
1. Today: delay-event cards by priority, with proposal and approve/change, plus lines at risk without an email
2. Delay event detail: event summary, impact tree with source badges, slack per customer line, proposal and draft
3. Orders at risk: default sort is priority
4. Customer deliveries at risk: reverse direction, read-only for sales

**Parked until the chain works end to end:** Inbox, supplier scorecard pages, settings beyond trigger thresholds, user management, Gmail.

**Style:** standard shadcn/ui (Vercel-style neutral, Geist). No bespoke themed looks.

## Stack
- **`apps/web`:** Next.js (App Router, TypeScript strict), Tailwind + shadcn/ui, TanStack Table, Recharts, Auth.js. Route handlers and server actions only for UI concerns.
- **`services/agent`:** Python 3.12, FastAPI, SQLAlchemy, Alembic, Pydantic, httpx, DuckDB for reading the analytics store, LLM provider interface (Ollama or fake).
- **Storage:**
  - Postgres 16 = operational DB (follow-ups, approvals, drafts, audit, users)
  - DuckDB/Parquet in `DATA_DIR` = read-only input
- **Docker:** `infra/docker/compose.yaml`; the root `docker-compose.yml` includes it.
- **Makefile:** `dev`, `test`, `seed-synthetic`, `import`, `replay`, `backtest`.
- **Tests:** pytest (agent), Vitest + Playwright (web). `make test` must pass before any task is done.

## Conventions
- **Domain language** in code and UI:
  - PO line, supplier account, item
  - MRP need date (`need_date`), supplier promise (`promised_date`, with history)
  - delay event, demand, cover, allocation, slack, proposal
  - follow-up, draft, approval
- **Small commits per task**, conventional commits.
- **Docs:** update `docs/progress.md` and `docs/decisions.md` with every non-obvious choice.
- **Conflicts:** stop and ask when a task conflicts with the plan or the spec.

## Autonomous / overnight mode
When the user says "overnight" or is away:

**Working**
- **Don't stop to ask.** When something is ambiguous, pick the most conservative option, write the assumption to `docs/decisions.md` (date, question, choice, why) and continue.
- **Small, verifiable steps.** Run the relevant tests after each step and `make test` at the end of each task. Never leave the repo with failing tests: fix or revert.
- **When blocked:** if a step is still blocked after ~30 minutes of attempts, record it and move to the next independent step. Never fake a passing test.

**Git**
- Commit locally after each green step, on a working branch.
- Never push, never change git remotes, never force anything, never merge to `main`.

**Allowed:** edit files in this repo; run make/pnpm/uv/docker compose for this project; install packages that are clearly needed (record them).

**Forbidden:**
- writing anything under `$DATA_DIR`, which is READ-ONLY
- deleting or moving files outside this repo
- network calls other than package registries and Docker images
- sending any email (SMTP/Gmail/Graph stay unimplemented or disabled)
- running the LLM

**No Ollama** unless the user explicitly says the GPU is free. Build everything LLM-dependent behind the provider interface, test it with the fake provider, and mark real-LLM checks "to run in the morning".

**Personal data:** never print, log, snapshot or commit real email bodies, subjects, senders, or supplier, customer or people's names.

**Reporting:** keep `docs/progress.md` updated. At the end, write `docs/overnight-report.md`: per task, done or not, test results, decisions and assumptions, problems, and what to check in the morning. Short and plain.
