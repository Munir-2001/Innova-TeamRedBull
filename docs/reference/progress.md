# Progress

One short demo note per phase (what works, how to see it, known gaps). Aggregates only — no rows, supplier or people names.

**16 Nov 2026:** from here on the work runs on Innova's live data (NDA signed), read from local files under `DATA_DIR`. Older entries mention synthetic data as it was then.

## Phase 0 — skeleton (2026-10-26) ✅

**What works**
- `make env && make setup && make dev` builds and starts postgres, migrate (Alembic), agent-api, agent-worker (removed 3 Nov) and web; all containers healthy. Web on :3000, API docs on :8000/docs.
- `GET /health` reports DB, Ollama (reachable + whether the configured model is pulled) and the last successful import job.
- Login with roles (planner / controller / admin), empty app shell with the seven spec screens as placeholders, Settings restricted to admins, sign-out. `make create-admin EMAIL=… NAME=…` creates the first user.
- Append-only `audit_log` (DB trigger), Postgres job queue + worker, JSON logs with email scrubbing.
- `make seed-synthetic`: 20 invented suppliers (IT/EN), 500 PO lines, exactly 2,000 emails in threads (PO sent, ack, confirmation with per-line dates, reminders, delay notices with reasons, expedite requests, partial-delivery questions, status checks, shipping notices, cancellations, plus closures/price lists/certificates), links, rule annotations, LLM-style notes (~5% wrong dates on purpose), monthly risk scores, production/customer chain. Deterministic by seed; ~21% of lines late. Ground truth (email kinds, lateness, dated promise history) goes to a separate `truth/` file, and tests check that nothing importable reveals a fact before it was known (as_of-safe).
- Code review + security review done; fixes applied (see decisions: auth throttle, per-request role re-check, deny-by-default routes, job transactions, container hardening, wider `.gitignore`).

**Tests (`make test`)** — ruff + mypy strict + eslint + tsc; pytest 77 tests, 97% coverage (incl. Postgres integration: audit immutability, job transactions/locking, auth throttle + audit, as_of leak checks on the fixtures); Vitest 53 tests, 100% of `src/lib`, plus a check that every page is guarded; Playwright 7 flows (login, roles, redirects, deactivation, API 401) against a real agent API.

**Known gaps / next**
- `docs/data-dictionary.md` still missing — reconcile the synthetic schema in Phase 1 (see decisions).
- Ollama model not pulled on this machine: `ollama pull qwen2.5:14b` (health shows `degraded` until then).
- Before go-live: app DB role with INSERT/SELECT only on `audit_log` (the app currently connects as the table owner).
- `make import` / `make replay` are stubs for Phase 1 / 2. Only ~43 lines are open at the export date, so Phase 1 checks should use dates through 2025 (lines open as of that date). IT/EN UI toggle and `as_of` picker come with Phase 1.

## Phase 0.5 — design system and UI on synthetic data (2026-10-26) ✅

**What works** (`make dev`, sign in, pick *As of → 30 Jun 2025* or open `/?as_of=2025-06-30`)
- Synthetic data now uses the real data-dictionary layout and names (`a/s/n/r`, `d_original`, `d_due`, parquet email tables, `predictions_test.parquet`, account groups, forwarder 19013047).
- Agent read API for every screen (`docs/ui-api-contract.md`), computed strictly as of the chosen date.
- Design tokens, app shell (collapsible sidebar, top bar, search/⌘K palette, as_of picker, replay band), light/dark/system theme.
- Screens: Today, Orders at risk (filter chips, saved views, column chooser, virtualised table, j/k/enter), PO line sheet + full page (risk reasons, promise chart, timeline with email expand, downstream), Follow-ups (to approve / sent, bulk approve, undo, reject with reason, side-by-side composer that flags dropped facts), Inbox, Suppliers + supplier page, Settings, `/dev/ui` component gallery in light and dark.
- Screenshots: `docs/archive/screenshots/phase-0.5/` (`make screenshots`).

**Tests (`make test`)** — lint/type checks both apps; pytest 165 (98%); Vitest 114 (≈98% of covered UI logic); Playwright 16 flows incl. every screen at as_of 2025-06-30 and a "no console errors on any screen" check.

**Known gaps / next**
- Approve/reject/snooze/do-not-chase/thresholds are previews (not saved) until Phase 3; triggers are simple preview rules until the Phase 2 engine.
- On 92k real lines `/today` (8 weekly snapshots) and supplier stats may be slow — measure in Phase 1.
- Italian UI toggle not done yet (EN only).

## Visual redesign "Bolla · DDT carbon set" — 27 Oct 2026
- **Demo:** `make dev`, open http://localhost:3000?as_of=2025-06-30, or see `docs/archive/screenshots/redesign-bolla/` (light and dark at 1440, plus Today at 1024 and 390). The Phase 0.5 screenshots in `docs/archive/screenshots/phase-0.5/` are kept for comparison.
- **Checks:**
  - lint and tsc clean
  - Vitest 180 tests, 97% coverage, including new token-contrast and carbon-stack tests
  - Playwright 16 passed
  - impeccable detector: no findings
- Screenshots: `SCREENSHOT_SET=<name> make screenshots`.

## Phase 1 — read-only replay on the real data (27 Oct 2026, overnight run)
- **Demo:** `make import` (92,600 lines · 516 suppliers · 31,140 scores; idempotent), then `make dev` and open http://localhost:3000/?as_of=2025-06-30.
- **Gate 1** (`tests/test_gate1_real_data.py`, runs when `~/Downloads/Innova_Work` exists):
  - open & received-later lines: 3,332 / 3,146 / 3,026 ✓
  - at-risk list equals an independent SQL implementation at all three dates ✓
  - no scores before Apr 2025 ✓
  - no facts after as_of ✓
  - lists < 1 s ✓
  - impact coverage reported (57.1 % / 52.2 %)
- **New:**
  - Customer deliveries screen (reverse impact)
  - Impact column in Orders at risk
  - planner filter (hidden while empty)
  - raw-email mapping

## Phase 2 — state + trigger engine (overnight run)
- **Demo:**
  - `make replay AS_OF=2025-06-30` → 506 follow-ups to approve on the real data (a rerun adds 0)
  - `make backtest` → `docs/backtest-2025.md` (target removed 3 Nov 2026; the report is in `docs/archive/`)
- **Gate 2:** all trigger and guard tests pass (table-driven); the backtest runs end to end in ~22 s; numbers documented, not tuned.

## Phase 3 — drafts + approvals, no sending (overnight run)
- **Demo:** `make replay AS_OF=2025-06-30`, then http://localhost:3000/followups?as_of=2025-06-30. Edit, approve (`.eml` in `services/agent/var/outbox`), undo, or reject with a reason.
- **Gate 3:** Playwright edit → approve → audit entry ✓; controller refused ✓; facts-check tests ✓; audit-role tests ✓.

## Phase 4 — inbox + KPIs (overnight run)
- **KPIs as of a date:**
  - customer deliveries affected per supplier
  - CSV export (supplier IDs only)
  - inbox suggested reply through the provider and facts check
- **Gate 4:**
  - KPIs = independent SQL for the top 3 suppliers ✓
  - Lighthouse a11y 100 × 6 ✓
  - `make test` ✓
- **Not done:** IT/EN UI toggle.
- See `docs/archive/overnight-report.md`.

## Impact chain — task 1: data contract (28 Oct 2026, draft)
- `docs/data-contract.md` lists the tables the app will import from the data machine:
  - po_lines, production_orders, production_components, production_customer_links, customer_lines
  - delay_events, supply_demand_links, risk_scores, stock_projection (optional; when it is absent the app runs in stock-unknown mode)
  - optional reference files
- For each table the contract gives types, required columns, replay rules per table, validation the importer enforces, and the gaps in today's export.
- No code changed yet. The Parquet importer and the synthetic generator follow in task 2.

## Impact chain — task 2: synthetic generator on the silver contract (29 Oct 2026)
- **What it is.** `make seed-synthetic` now also writes `$DATA_DIR/contract/`: the 12 Part A tables of `docs/data-contract.md`, with silver's exact columns and types, plus `stock_projection` and a `MANIFEST.json`. The named cases go to `truth/chain_cases.json`, which the importer never reads.
- **Check a package:** `make contract-check`. It validates the manifest, version, tables, columns, types, keys, nulls, allowed values and row counts, and reports every problem together.
- **Synthetic world** (seed 7, export date 31 Dec 2025, the named delay events sent in the week of 16 Jun 2025):
  - 20 suppliers, several of them shipping several components
  - 365 customer lines, 360 production orders, 1,319 component lines, 462 PO lines
  - 65 delay events, plus BOMs, item master, Cyberplan pegging and moves, lead times, and stock per item
- **Named cases:**
  - fan-out: 1 supplier → 3 components → 4 production orders → 4 customers
  - stock covered / short / unknown
  - partial split; ship vs arrival date; forwarder ETA; order-level event; medium-confidence link
  - on-time confirmation; anticipation; two POs for one item
  - shared BOM; phantom and non-phantom BOM; BOM version change; missing unit conversion (KG vs NR)
  - customer line whose production order is created after the event (BOM demand)
  - one pegging row that disagrees with the as-built link
- **Tests:** `test_contract_chain.py` checks:
  - the schema equals Part A of the doc
  - every case is present
  - facts are known in order
  - codes have the right format
  - the data is deterministic

  `test_contract_reader.py` checks that a valid package passes and that each kind of defect is reported.
- **Code review (python-reviewer) fixes:**
  - The manifest must be a JSON object with `synthetic`, an ISO `export_date` and a row count for every table.
  - NaN and empty strings count as missing.
  - Orphan links are reported as warnings.
  - Other seeds build every case.
  - No row is dated after the export date.
  - The package is written atomically.
  - New `--chain-seed` option.
- **`make test`:** pytest 315 (97%), Vitest 165, Playwright 19.

## 31 Oct: silver package, schema export, full suite, Phase 0 started (31 Oct 2026)
- Package `for_black_laptop_2026-10-31` filed under `docs/silver/2026-10-31/`; working docs updated (`docs/agent-plan.md` §2 and §10, `docs/decisions.md`).
- `docs/contract_v3_schema.md` exported for silver (`innova-agent contract-schema`), with a test that it equals the code.
- `make test` before Phase 0: lint clean, pytest 318 (97 %), Vitest 165, Playwright 19.
- Phase 0 technical plan: `docs/phase0-plan.md`. Scaffolding `reference/schema.py` (config + column lists).

## Phase 0: reference engine ported (31 Oct 2026)
- **What it is.** `services/agent/src/innova_agent/reference/` reproduces silver's `build_supply_demand_links.py` and `build_impact_v0.py` on a contract package: `links.py` (SQL on the contract views: events → level-1 demands → sub-assembly climb → customer links, pegging first → BOM where-used → confidence), `allocate.py`, `impact.py` (supply with and without the delay, extra days short, propagation, slack, proposal, priority), `invariants.py` (25 checks on every run), `compare.py` (parity report, aggregates only), `run.py` (whole package → `impact_links` / `impact_events` + `report.md`). Plan and table mapping: `docs/phase0-plan.md`.
- **Commands.** `make impact-run` (or `innova-agent impact-run --data-dir D --out O [--arrival announced|risk] [--aggregates-only]`) and `make impact-compare OURS=… REF=…` (`innova-agent impact-compare --ours O --reference R`, where R is a folder of parquet files or silver's `impact_v0.duckdb`). The report and the compare output hold counts only; `--out` under the data dir is refused; on a real package the CLI says which files must not be shared.
- **Tests:** `tests/test_reference_*.py`, 200+ cases: hand tables for every impact rule and proposal branch; the synthetic package for the named cases (fan-out, pegging before/after as_of, BOM-only, shared/phantom/non-phantom BOM, BOM version, order-level, already-shipped, two POs, partial split, ship vs arrival, forwarder, announced vs risk, stock unknown/covered, unit mismatch); copies of the package for the level-2 climb and its six exclusions, per-event as_of, the final-value-date shuffle (output must not change), the invariant gate, the CLI and the compare verdicts. A mutation check confirmed each as_of filter and the climb are caught by a test.
- **Synthetic run (seed 7, announced):** 65 events, 378 links (238 as-built via pegging, 137 BOM, 3 without customer), 47 events hit, 43 with late customers; proposals ask_partial 22, chase + reconfirm 21, accept 18, chase 4. Risk mode moves 168 covers.
- **Review (python-reviewer):** no parity defect found; fixed: compare now checks every shared column and reports event misalignment; outputs are written before the invariant gate raises; `prodlt` grouped on normalised codes; tie-count check added to the report. Quirks kept for parity and the deliberate divergences are in `docs/decisions.md`.
- **For silver (the Phase 0 acceptance gate):** write the real package per `docs/contract_v3_schema.md`, then
  `innova-agent contract-check --data-dir <pkg>`; `innova-agent impact-run --data-dir <pkg> --out <out> --aggregates-only`; `innova-agent impact-compare --ours <out> --reference <path to impact_v0.duckdb>`; repeat with `--arrival risk` against the risk run. Send back `report.md` and the compare output only. Expected residual differences: tie-breaks on equal need dates (counted in the report), code normalisation (see decisions).
- **`make test`:** lint clean, pytest 510 (97 %), Vitest 165, Playwright 19.

## #20 bom_line key, parity kit doc (31 Oct 2026)
- `bom_line` key now includes `md_riga`; `docs/contract_v3_schema.md` regenerated; duplicate-child case `duplicate_bom_child` in the generator; tests: the package needs `md_riga` to pass, the engine reads both rows (BOM demand qty follows the larger row).
- `docs/parity-kit.md`: what silver runs (contract-check → impact-run announced and risk with `--aggregates-only` → impact-compare), the join keys and columns compare needs, the targets (announced 314 / 293, proposals 502 / 228 / 65 / 21; risk 423 / 389, 393 / 288 / 101 / 34), the expected residuals.
- `make test`: lint clean, pytest 513 (97 %), Vitest 165, Playwright 19.

## ChainData + the nine tools + risk_scores (31 Oct 2026, #11 groundwork, #3)
- **`data/`** (`13bf90f`): `ChainData` protocol (`base.py`, one method per question, every read as of a date) and `ContractData` (`contract_data.py`) over the contract package. Events, demands and other supply are the reference engine's own tables, built once and served per event; PO-line reads blank the receipt (and `closed_flag`) until it is known and never serve end-state dates; stock from the latest snapshot on or before as_of. 28 tests, including parity with `run_reference`.
- **`tools/`** (`eb62fd1`): `models.py` (Pydantic I/O, every output has `as_of` + `sources`, no truth column), nine tools `run(ctx, input)`, `context.py` (ToolContext, DecisionLog: memory + audit), `registry.py` (name → fn + JSON schema; `call` validates, traces hashes only, returns typed error records). `impact` reproduces `run_reference` on every synthetic event in both modes and takes a what-if arrival override; `propose_action` keeps the reference proposal and adds urgency H/M/L with a trace; drafts are template → provider → facts check, never sent. 61 tests (one through Postgres for the audit row).
- **`risk_scores`** (`d36d583`): contract table (optional; `as_of, a, s, n, r, p_late, expected_slip_days, top_reasons`), weekly synthetic scores (seed 7: 2,267 rows) and the `risk_predicted` case; `docs/data-contract.md` B5/B6 and `docs/contract_v3_schema.md` regenerated; `ContractData.risk_scores(as_of)` serves the latest Monday on or before as_of.
- Engine logic untouched (parity run on silver pending, #10).
- `make test`: lint clean, pytest 609 (97 %), Vitest 165, Playwright 19.
- **Next:** the fixed pipelines (`run_daily_triage(as_of)`: triage + impact in the tool order of `docs/agent-plan.md` §4, predicted-late lines from `risk_scores` through the same chain), API endpoints, the 20 synthetic delay cases (#11).

## Daily pipeline + 20 eval cases (2 Nov 2026, #11)
- **`pipeline/`**: `run_daily_triage(data, as_of, options)` (triage → chain per announced event → predicted-late pseudo-events through the same chain → rank → summary + `impact_events`/`impact_links` in the engine shapes). `PipelineOptions` (`from_settings`; new setting `RISK_SELECTION` = top_k | p_min). `ChainData.engine_tables_for` runs the ported links step on pseudo-events; `WithPseudoEvents` serves them to the tools. The nine registry tools are unchanged; no tenth tool.
- **Eval cases**: `evals/delay_cases.jsonl` (20: 15 named, 5 new; two on package copies), `innova-agent eval-cases` / `make eval-cases` (refuses a non-synthetic package).
- **Tests**: `tests/test_pipeline.py` (parity with `run_reference` on every event day in both modes, fixed order and traces, predicted selection rules, ranking table, drafts, as_of, determinism) and `tests/test_pipeline_cases.py` (each case reproduced on the regenerated package, defining properties, CLI regeneration equals the file).
- Engine logic untouched (silver's parity re-run pending).

## Parity fixes, risk_scores sets, pipelines and API (2 Nov 2026, #10, #3, #11)
- `6c5970f` **parity fixes (#10)**: `need_item` in the `impact-compare` link key; deterministic tie-break `(need_date, level, pa, ps, pn, pr, ca, cn, cr)`, supplies `(date, qty)`; other open PO lines keep their full qty (as the reference). Silver re-runs against `impact_v0b*`.
- `5ae8718` **risk_scores (#3)**: `scored_by` + `model_version`; key includes `scored_by`; the app reads `tuned_train_only` by default; settings `RISK_SCORED_BY`, `RISK_TOP_K`, `RISK_P_MIN`, `RISK_SELECTION`.
- `73d1974` **pipeline (#11)**: `run_daily_triage(as_of)`: announced emails of the day and predicted-late lines through the same tool chain in the fixed order, ranked by urgency, worst margin, priority; `evals/delay_cases.jsonl` (20 cases, `make eval-cases`).
- **API (#11)**: `GET /ui/events-meta`, `GET /ui/events`, `GET /ui/events/{key}`, `GET /ui/events/{key}/links`, `POST /ui/events/{key}/decision` (audit row only). Shapes in `docs/ui-api-contract.md` "Impact events (#11)".
- `make test`: lint clean, pytest 703 (97 %), Vitest 165, Playwright 19.
- **Next:** dashboard on these endpoints (#12): Today with the announced / predicted mark, event detail with the impact tree, accept / edit / reject, assistant panel.

## Dashboard: Today and the delay event detail (2 Nov 2026, #12 first part)
- **Today** (`/`): the day's announced and predicted items from `GET /ui/events`, ranked as the API returns; source / mode / urgency filters in the URL; summary from `summary`; Predicted rows always say "our estimate" with p_late; link-by-hand mark; j/k + Enter.
- **Delay event** (`/events/[key]`): summary (arrival parts, delay, link confidence; p_late and reasons when predicted), mode switch, impact tree (levels, as-built/BOM, MRP pegging badges, cover base → new, new completion, customer due and slack, "late by N days" in red), proposal with the trace as "why", draft (draft only, copy; hidden when link by hand), Accept / Edit / Reject (server action, audit row) and the decision log.
- **API**: `GET /ui/events/{key}/decisions` added (contract doc updated).
- Assistant panel: next part of #12.

## Assistant panel, rule-based (2 Nov 2026, #12 second part)
- **API**: `POST /ui/events/{key}/assistant?as_of&mode` (`api/assistant.py`, package `assistant/`): keyword router en/it → fixed tools through the registry (why → `propose_action`; what if → `expected_arrival`, `impact` with arrivals, `propose_action`; which customers → `impact`) → it/en template → numbers validator (shared with the future LLM loop). No LLM. Contract in `docs/ui-api-contract.md`.
- **UI**: "Assistant" panel on the event detail: Why this urgency? / What if it arrives on… (date + optional qty) / Which customers are late? / free text; answer, facts, "Tools used" with inputs. Server action adds the token.
- `make test`: lint clean, pytest 908 (97 %), Vitest 210, Playwright 27 passed (4 screenshot tests skipped as usual).
- **Next:** the LLM loop (silver Mac model check first), reusing `assistant/validate.check` and this path as its fallback.
- **2 Nov 2026, #12 assistant model loop:** `assistant/llm_loop.py` behind `ChatProvider` (Ollama `/api/chat`, fake, scripted): read-only tools only, max 6 calls, 30 s, numbers check, any failure → the rules with `fallback_reason`; `ASSISTANT_MODE=rules` stays the default. Panel shows "Answered by the model / the rules" and the fallback note. `evals/assistant_tools.jsonl` (11 cases) + `make eval-assistant` (scripted: 11/11). Real qwen2.5:14b check: run on silver when GPU free.
- **2 Nov 2026, #12 demo mode:** `?demo=1` on Today (synthetic only): replay-day picker (2025, ≤ export date) labelled "Replay: <date> — our estimates on history", 4 demo cases derived by `GET /ui/demo-cases` (announced, predicted, High with customers late, accept), and Reset (`POST /ui/demo/reset`, planners/admins): one append-only marker hides the demo cases' decisions and goes back to the anchor; audit rows untouched; real package → 409.
- 2026-11-02: deployment kit for Innova on-prem: `docs/deploy/innova-onprem.md` (hardware, compose + Ollama on host, read-only access from IT, nightly job, roles, backups, logs, privacy).
- 2026-11-02: presentation kit (synthetic): `docs/presentation/` architecture.svg + README; screenshots set `docs/screenshots/presentation` (Today in demo mode, event detail, assistant panel).
- 2026-11-02: real-size performance: `make seed-real` (4.4M components, synthetic) + `make bench` / `make bench-web`. Package loaded into DuckDB memory, indexed per-line reads + memos, assistant reuses the day's pseudo-event tables, optional `/links` paging. Nightly 26.6 → 4.2 s, cold API 13.8 → 2.3 s (the old cold run broke Today: web timeout 10 s), peak RSS 4.3 → 1.3 GB, assistant p95 641 → 120 ms; outputs identical (docs/perf.md).
- 2026-11-02, #23 nightly jobs: `innova-agent nightly` / `make nightly CONFIG=…` runs export (read-only views → contract package + check), extract (silver's v3 prompt via the provider interface, insert-only resumable store keyed by message-id) and score (silver-style xgboost + isotonic card → `risk_scores`, idempotent per week and set), then swaps `current` atomically. Synthetic tests only (nightly package 100 % covered); silver tests on real data (`docs/nightly.md` §6).
- 2026-11-03, #12 Italian UI: every screen in Italian by default with an IT/EN toggle in the top bar (cookie), typed dictionaries (`src/lib/i18n`), dates dd/mm/yyyy and Italian number separators from one module (`lib/format.ts`); the assistant takes the UI language when the question is ambiguous.
- 2026-11-03, #12 supplier drafts: one IT/EN draft per action (chase, ask partial, chase + reconfirm) from tool facts only, every number checked by the assistant validator; event detail has a language switch, Copy and Open in mail app (mailto, no recipient), both logged to the audit trail; no send.
- 2026-11-03, #12 exports: Today list (current mode, source and urgency filters, with the planner decision) and the decision log (date range, from the audit log) as CSV (UTF-8 BOM, `;` in Italian) and A4-landscape PDF (fpdf2, Geist), labels and formats in IT/EN, predicted rows marked our estimate; "Export" popover on Today.
- 2026-11-03, #12 design critique of the Italian UI: Today shows the day's emails first and the predicted-late lines second (first 10, grouped by urgency), counters are filters, Media is orange (amber only for replay); the event detail puts the decision (proposal + Accept/Edit/Reject, sticky) at the top; the agent adds it/en display text for reason, trace, risk reasons and demo labels (machine fields unchanged); plurals via Intl.PluralRules; tokens darkened to WCAG AA (axe check in Playwright); phone layout with a menu sheet. Screenshots: `docs/screenshots/presentation-it` (Italian) and `presentation` (English).
- 2026-11-03: #10 closed (parity confirmed on `15d4abf`). Post-parity fix A merged: BOM lead time reads only orders completed by as_of (`docs/post-parity/prodlt-hindsight.md`); silver re-run pending.
- 2026-11-03: post-parity fix B merged: other open PO lines supply their open qty known at as_of; short received lines stay in supply (`docs/post-parity/open-qty.md`); silver re-run pending.
- 2026-11-03, #12 small open items: Today's urgency group headers count the whole section ("Alta · 26 (10 mostrate)"); the supplier-KPI CSV follows the UI language (IT headers, `;`, decimal comma; EN with `,`), like the Today/decision exports; optional contract table `supplier_profile(supplier, language)` (Part B7, schema doc regenerated, generator: 12 it / 4 en / 1 de / 3 missing), read through ChainData; the draft opens in the supplier's language (it/en; English for de/fr/es; else the UI language) and shows "lingua fornitore: EN". Silver export of `supplier_profile` pending.
- 2026-11-03, #12 role model v2 and planner scoping behind settings (`ROLE_MODEL=legacy|v2`, `PLANNER_SCOPING=off|on`, defaults unchanged): one permission table (`roles.py`, capabilities sent to the web), migration 0006 (planner → buyer, controller → mrp_controller, reversible; shared supplier assignments, buyer-code kind), scoping as a filter over the day's run in every item endpoint, exports and demo cases (out of scope = 404), admin page Settings → Supplier assignments, Today note "Solo i tuoi fornitori". e2e second pass with v2 + scoping.
- 2026-11-03, #12 demo mode on real data behind `DEMO_REAL_DATA` (default false = 409 as before) and optional `DEMO_ANCHOR_DAY`: same data-driven cases on a real package, missing roles named in the panel, reset marker unchanged (append-only), "Dati reali" badge, logs with counts and keys only. Tested on a synthetic copy marked non-synthetic; silver instructions in `docs/demo.md`.
- 2026-11-03: repo cleanup part C: new README, `docs/architecture.md` (system diagram + pipeline file table), `docs/README.md` index, `CONTRIBUTING.md` (branch flow); superseded docs and old screenshot sets moved to `docs/archive/`.
- 2026-11-03: repo cleanup part B: removed the noop job worker (and its compose service), the v1 trigger backtest (`make backtest`; report archived), the v1 `GET /today` KPI endpoint and unused web components and font packages. Everything else of v1 is still used by a sidebar screen, the final screens or the e2e setup, so nothing moved to `legacy/`; the keep / delete table is in `docs/decisions.md` and the v1 parts are listed in `docs/architecture.md`.
- 2026-11-03, #7 margin with the time terms (post-parity): customer margin = due − (new completion + T2), T2 per family of the produced item from the optional `time_terms` table and `item_master.ar_famprod` (optional column), setting `MARGIN_T2=median|p80|off` (default median; `off` = the reference slack, PARITY with main). `impact_links` gains `t2_days` / `t2_source`; invariants include T2. Synthetic effect (announced, median): late hit links 104 → 128, events with a late customer 41 → 45, 4 proposals `chase` → `ask_partial`; 14 eval cases change. Silver: export `time_terms` + `ar_famprod`, re-run (`docs/post-parity/time-terms.md`).
- 2026-11-03, #12 screens the proposal promises: supplier reliability chip on Today ("ritardi 28%", orange from 50%, from `supplier_history`) and a supplier card on the detail (late share, mean days late, p80 re-slip, lines); the proposal's one-line reason in IT/EN from the worst link with the margin including T2 (row and detail; machine `reason` unchanged); the impact tree names the T2 next to each margin; optional email text (`email_bodies`, `SHOW_EMAIL_TEXT=false` by default, collapsed card, never logged or exported). e2e specs updated but not run here: `events.spec.ts`, `i18n.spec.ts`.
- 2026-11-03: `docs/team-guide.md`: every step from email to decision with its input, code, output and command, plus the team checklist; linked from README and the docs index.
- 2026-11-03: `docs/repo-map.md`: every folder and file of the repo with a one-line description (checked by hand, every path verified against `git ls-files`), a folder diagram, the agent data flow and the web screen → component → API diagram; linked from README, the docs index and the team guide.
- 2026-11-03: machine profiles: `MACHINE=laptop|silver` in `.env` (unset = laptop). On a laptop every opening point (contract package, analytics store, importer, nightly export/score, evidence, bench, label-score, API → 503) refuses data not marked synthetic; `make env PROFILE=silver DATA_DIR=…` sets up the silver Mac; `make whereami` / `innova-agent whereami` prints the profile, the data's synthetic/real marker and the flags with a ✓/✗ line. Table-driven tests on synthetic copies with the flag flipped; the real-data gate tests run only on silver.

## Repo restructure (4 Nov 2026)

**What changed**
- The running system is in `system/` (agent, web, infra, config, evals, silver); retired material in `previous-materials/` with a README per item. Paths updated in the Makefile, compose files, Playwright config, tests, CLAUDE.md, README, CONTRIBUTING and the living docs.
- Inbox, Follow-ups, Suppliers and `/dev/ui` removed from the app, with their endpoints, CLI command and tests (`docs/reference/decisions.md`, "Repo restructure, 4 Nov").
- Docs cut to four entry points; the rest under `docs/reference/`. `docs/repo-map.md` regenerated for the new tree.

**How to see it:** `make test` (lint, mypy, pytest, Vitest, Playwright) and `make dev`.

## archive/ (4 Nov 2026)
- `previous-materials/` renamed to `archive/` (`parked/`, `docs/`) with a per-file table in `archive/README.md`; the port plan, UI brief, UI guide and two manual web scripts archived too.

## Step pages (4 Nov 2026)
- `steps/01..09`: one page per process step with a generated code walkthrough and file list; `docs/file-index.md` (every file, one home, its tests, who imports it); `docs/system-map.md`; `docs/follow-one-email.md` (`make trace`). `make step-docs-check` and a docs-only GitHub Actions job keep them equal to the code.

## README and status (4 Nov 2026)
- One-page README with the nine-step diagram and a status table generated from `docs/status/silver-latest.md`; the step pages' status sections come from the same file; the docs index lists every living doc.

## Ten steps (4 Nov 2026)
- `steps/` now has one folder per box of the 10-box process diagram, with a `steps/README.md` diagram and generated status table; status, file index, README and follow-one-email use the same numbering.


## Pipeline code in steps/ (5 Nov 2026)
- The extraction, linking, engine and daily-run code moved (whole files) into `steps/s01..s09` and `steps/shared`; each step page now shows its inputs, outputs, scripts, the SQL read from the code, shared code, tests and a per-step diagram. Synthetic impact run byte-identical before and after.

## Setup guide (5 Nov 2026)
- `docs/setup.md`: what runs where, prerequisites, laptop quick start, Postgres and DATA_DIR access, live data on silver (contract package, nightly job, schedule), running one step, troubleshooting from real failures. Verified on a fresh clone of `main` and on synthetic stand-ins for the live paths; linked from README, CONTRIBUTING, docs/README, steps/README and the Docker README.
- New: `make db-shell` and `make data-shell` (both read-only, tested), `make test` stops early without `.env`. Fixed: seeding next to a contract package (the nightly's `current`), and `make eval-cases` writing to the wrong folder.
- The nightly now derives the app's analytics store from each package (`analytics` step), so `DATA_DIR = <output_root>/current` serves every screen; `make reload-data` after each night. Verified on synthetic stand-ins (DuckDB and Postgres ERP sources): every API endpoint and web page 200.

## Pipeline cleanup: each step its own code (6 Nov 2026, branch `cleanup`)
- `impact.py` and `links.py` are split into their step folders (arrival in step 4; other supply and shortage in step 5; demand, BOM and production in step 6; customer links and slack in step 7; proposal, urgency and draft templates in step 9); `steps/pipeline/` calls them in order. The daily run and the eval cases moved to the app (`innova_agent/pipeline`, `innova_agent/evals`), since they call the app's tools.
- Synthetic engine run identical before and after in all four modes (announced/risk x T2 off/median: impact-compare PARITY, parquet tables equal); the 20 eval cases regenerate identical; 1480 agent tests pass. Silver's parity run on the 816 real events is still to do before merging.

## Working days in the engine (9 Nov 2026, branch `feat/workdays-value`, part 1)
- `steps/shared/workdays.py` (moved from the app); setting `WORKDAYS` (default off) puts the ship days on the Italian calendar; new columns `delay_working_days`, `slack_working_days` (impact_links) and `max_delay_working_days` (impact_events), always filled. Synthetic run: every pre-existing column identical in the four modes, impact-compare PARITY.

## Value of the delay (9 Nov 2026, branch `feat/workdays-value`, part 2)
- New `impact_links.customer_line_value`, `impact_events.value_customers_late` (distinct late customer lines, null when one has no value) and `value_po_delayed`; in the impact tool and `GET /ui/events/{key}`; the event detail shows "Valore esposto al ritardo". Synthetic run: every pre-existing column identical in the four modes, PARITY.

## Real-data safeguards (11 Nov 2026)
- Rule change: this laptop runs on real data, only under `~/InnovaData/`; tests and CI stay synthetic (`docs/reference/decisions.md`, "Real data on this laptop").
- `MACHINE=local` in the lock: real data only under `REAL_DATA_ROOT` and outside the repo (symlinks followed); `laptop` unchanged; tests forced to laptop + fake LLM.
- `profiles/local.example.yaml` → git-ignored `profiles/local.yaml`; `make check` (whereami + contract-check), `make dev`, `make nightly` read it.
- Real-data guard: `make hooks` (pre-commit on staged files), CI job `real-data-guard` (whole tree), `make guard`; synthetic codes registered in `system/agent/scripts/synthetic_codes.txt`.
- **How to see it:** `make guard`; `make check` after creating `profiles/local.yaml`; `uv run pytest tests/test_real_data_guard.py tests/test_profile_env.py tests/test_machine_lock.py`.

## PDF attachments in the nightly extraction (12 Nov 2026)
- Step 01 reads the text layer of the PDFs attached to incoming emails (`steps/s01_email_in/attachments.py`). The only filter is a page limit (60); the cleaning keeps every line with order data. Step 02 sends body + PDFs (and the PDFs of earlier thread messages as context) in one call (prompt v3pdf), and confirms dates and quantities against the body and the email's own PDFs.
- Report: `docs/reference/pdf-attachments-report.md`. Not done: an LLM run with PDFs, OCR for PDFs without text.
- 14 Nov, review fixes (#46): PDFs off by default (`extract.read_pdfs`), `num_ctx` 16,384 with smaller budgets and the prompt size per email, PyMuPDF 1.x imported lazily, one shared date recogniser (`steps/shared/dates.py`), forwarded PDFs as context, `explicit_pdf`, fair attachment budget, PDF counts, `pdf_truncated`, label-score per `prompt_version`. To run on silver: the 200-email pilot, the cleaning loss with the new recogniser, the full-mailbox time of both passes, the pypdf / pdfminer comparison.
- 14 Nov: the PDF text layer is now read with pdfplumber (MIT) instead of PyMuPDF (AGPL-3.0), after a comparison of nine libraries (report §8): the only one that kept every table row on one line, as PyMuPDF did. Test PDFs are written by hand. To confirm on silver: the 40-PDF accuracy set.

## Order confirmations, step 1 of 6: PDF reader on Claude Haiku (15 Nov 2026, branch `feat/confirmations`)
- New `steps/shared/llm/anthropic.py`: `PdfJsonExtractor`, `FakePdfExtractor` (default), `AnthropicPdfExtractor` (httpx, model `claude-haiku-5-5`, forced schema tool, injectable HTTP client), `build_pdf_extractor`. Off by default; not called by the app yet. Tests: `test_llm_anthropic.py` (no network). Manual check: `system/agent/scripts/try_pdf_extractor.py`, needs `ANTHROPIC_API_KEY`, to run only after the data agreement with Innova.
- No existing code changed except the docs tool's entry point list (decisions, 15 Nov). Synthetic engine run byte-identical before and after in all four modes (announced/risk x T2 off/median), impact-compare PARITY.

## Order confirmations, step 2 of 6: reading and normalization (15 Nov 2026, branch `feat/confirmations`)
- New package `steps/confirmations/`: `schema.py` (values as text, forced-tool schema, no personal fields), `prompt.py` (`conf-v1`), `normalize.py` (numbers IT/EN with the ambiguity rule, dates via `steps/shared/dates.py`, order references, units), `read.py` (`select_pdfs`, `read_confirmation` with status). Manual check: `system/agent/scripts/try_confirmation_reader.py` (not run: needs the key and the data agreement). Nothing stored, nothing wired into the app.
- Tests: normalization, PDF selection, three synthetic layouts (Italian 2 pages, English, Italian "Vs. riferimento") and the error paths, all with the fake extractor; conftest guards (no key, no request to api.anthropic.com) with their own test.
- Synthetic engine run byte-identical before and after in all four modes, impact-compare PARITY.
- Next (step 3): store the readings, match order references and items with the ERP purchase orders.

## Order confirmations, step 2b: fixes after the first real run (15 Nov 2026, branch `feat/confirmations`)
- The first real run on 3 confirmations showed swapped item codes, `date_kind` always unknown, the requested date never filled, a date missing although in the evidence, and one `schema_error` with no detail. Fixed in `steps/confirmations/`: swapped codes put back by the Innova code shape (`item_fix`), date kind from the label (`date_kind_source`), `missing_but_in_evidence` flag, type tolerance (`from_number`, out-of-enum fallbacks, `coerced`), `error_fields` on schema errors, order references with a year, prompt `conf-v2`.
- Synthetic layouts A, B, C now reproduce those cases in shape. Synthetic engine run byte-identical in all four modes, impact-compare PARITY.
- To do: re-run the script on the same 3 confirmations and compare with the first run.


## Order confirmations, step 2c: Innova's order reference by label, stability check (17 Nov 2026, branch `feat/confirmations`)
- The second real run (conf-v2) showed a supplier code taken as the order number, the supplier code copied into `innova_item`, and answers changing between runs on the same PDF. Fixed in `steps/confirmations/`: prompt `conf-v3` (every header reference with its label), the code chooses Innova's order by label (`order_ref`, `order_ref_source`), `parse_order_ref` refuses numbers glued to letters, `innova_item` cleared when equal to `supplier_item`. The script gets `--repeat N` (stability report on stderr, no values).
- Tests: targeted confirmation, guard and Anthropic tests green, `make lint` (Python part) and `make step-docs-check` green. Not run in this step: PARITY and the full `make test` (no file the engine uses changed); the web lint (pnpm not installed on this shell).
- To do: re-run the script on the 3 confirmations with `--repeat 3`.

## Order confirmations, step 2d and PR preparation (17 Nov 2026, branch `feat/confirmations-pr`)
- Third real run (conf-v3, 3 confirmations × 3 repetitions): right order number and stable lines on all 3. Fixed the three defects left: empty markers ("N/A") become None, header references without digits are dropped before the choice (a person's name came back once), the currency is kept only when it looks like one. Prompt `conf-v4`.
- Branch copied to `feat/confirmations-pr` and rebased on `origin/dev` (#43, #46, #47, #48); `feat/confirmations` kept as it was. Wiring the extractor to the consent guard (#52) is the next step.
## Follow-ups of the #46 review (17 Nov 2026, branch `fix/pdf-followups`)
- Done, with tests: the date reader no longer reads "may 12 units" / "marzo 15 pezzi" as dates (1); `num_ctx` 6,144 body only and 16,384 only with PDFs (2); `explicit_pdf` is `explicit` in Part A's `delay_events`, the store keeps the detail (3); a terms page with a date, week number or quantity is kept (5); `scripts/check_ollama_tokens.py`, a one-off check of Ollama's token counts on invented text (6). Already done before: mailbox `read_pdfs` default `False` (4), the old-schema store test (7). Choices in `decisions.md` (17 Nov).
- **Not yet run (6):** `cd system/agent && uv run python scripts/check_ollama_tokens.py` with `--num-ctx 6144` and `--num-ctx 16384`. This laptop does not have enough VRAM for the extraction model; run on silver when the GPU is free. Exit 1 = `ctx_full` cannot be trusted.
- To re-measure on silver: the body-only event count with the tightened date reader (was +18 with the loose pattern), and how many more terms pages the PDF cleaning keeps.

## Overnight build (17 Nov 2026, branch `unsupervised-build`)
- T01: order-level events carry their PO line's `item` (`item_raw` keeps the email's); the link replay compares `item` (real: 562 of 754 joined rows agree, other counts unchanged).
- T02 (shared sender domains, empty sender key): built, gate green, but held back: 141 real emails without a sender key move the replay's builder counts (no event changes). Owner decides; see decisions 17 Nov.
- T05: `EmailInput.pdf_text` (own PDFs only, `own_pdf_text`) feeds the builder's date check; `explicit_pdf` is written as `explicit` in `delay_events` (Part B, B13).
- T03: rule links collapse whitespace runs after the cut (8,000 whitespace characters now run in well under 2 s); package years computed once per `PackageIndex`; `fix_item`'s catalogue scan memoised. Same links; real replay identical and 120 s → 18 s.
- T16 (#54) Today shows Late / Confirmed / Open question (counters + row pill, filter in the URL).
- T19 (#53) Order-confirmation check ported (not wired): `confirmation_check.py`, `confirmation_verify.py`, 103 tests.
- T14 (#51) `innova-agent simulate` / `sim-compare`: deterministic, resumable day files on a private package copy.
- T17–T18 (#52) Cloud consent guard, `HaikuProvider` (stub-tested, no call made), `agents/` base + factory + Analysis agent.
- T04: decisions and draft uses carry the item's `event_key`; a stale page gets 409 and logs nothing (API, web, `ui-api-contract.md`). Playwright not run (no browser on this machine).
- T06 (#59): month-first dates English only and not before a unit word; terms pages kept when any line has order data; `num_ctx` 6,144 (v3) / 16,384 (v3pdf) unless set; old-store migration test. Real replay identical (1,136 events, 716 on silver's PO line).
- T07: a night with `extract` on the fake provider is refused on data not marked synthetic; the extract step asks `status()` first and fails (storing nothing for those emails, `current` kept) after 3 provider errors in a row or when every email fails.
- T08: one nightly at a time (flock on `<output_root>/.lock`, a second run refused with exit 2 and nothing written); the nightly's default day is today in Rome.
- T09: the export's `export_date` follows the data when it is more than 7 days behind (`data_through`, `run_date` in the manifest, old manifests still open); `/ui/events-meta` gives `data_through` and `last_complete_day`; Today's empty day links to the last complete day (default day unchanged).
- T02a: `sender.shared_domains` (default empty) taken from the held-back T02 patch; the empty-sender-key half stays for the owner. Real replay identical.
- T10–T11 (#50) Store core with additive migrations, run catalog, originals registry, readings store keyed by model (not wired yet).
- T12 (#49, S8) Mail store without addresses and the store-backed events reader; `simulate --source store`.
- T13 (#49) `innova-agent readings-import` (`make readings-import`), tested on stand-ins; the real import is for the owner.
- Stores wired into the nightly, all off by default: `stores.root` (run catalog, mail + readings stores), `originals_registry` verified first, `extract.readings: v2`, `source: store` through the CLI's lazy store reader; a default night is unchanged byte for byte.
- T15 (#51, #54) Simulation mode in the app: clock as audit row, stepper + Time pass, amber band, /simulation page; off unless SIM_ROOT and SIM_ID are set.
- T20: docs for the live pipeline with PDF attachments after #46 (step 01/02 pages, nightly.md, setup.md, email-pipeline-note.md), `CONTRIBUTING.md`: PRs against `dev`, GitHub as the single source of truth (#17); `docs/overnight-report.md`.
- B1 (#52) One `agent_run` audit row per assistant answer (rules or model path; names, counts, trace hashes, `sim_id`; no text); the answer survives a database that is down.
- B2 (#52) Email agent around `draft_supplier_email` (`AGENT_EMAIL_PROVIDER`, template fallback); same drafts while the setting is empty; one `agent_run` row per generated draft.
- B3 (#51) Event page: decisions recorded in a simulation say so (it/en); `events-meta.sim_id`.

## Adversarial build: audit fixes, the PDF reader behind the guard, Haiku in the nightly (19 Nov 2026, branch `unsupervised-build`)
Analysis, review, then implementation (plans of 19 Nov); choices are in `decisions.md` under 2026-11-19.
- W3-2 The cloud guard refuses a switch-like `CLOUD_LLM_CONSENT` (`false`, `0`, under 6 characters).
- W3-3 The fake provider is refused on real data on every machine; the mailbox is under the machine lock.
- W3-1 (T07) Timeouts of a provider proven alive are stored as the emails' failures, so a poison email stops after `max_attempts`.
- W3-6 Migration guard: DuckDB splits and types the statements, the text rules run per statement; the select guard refuses dollar and escape strings.
- W3-5 `simulate --source store` opens the readings store read-only.
- W3-4 The events step fails when `delay_events.reading_key` has no reading while there is mail; `extract_key_differs` in its counts.
- W3-7 Readings import: the batch id holds the reading key; a read-only pre-flight refuses reused export ids and an import after a v2 night.
- W1 The confirmation PDF reader goes through `HaikuProvider.extract_json_pdfs` and the cloud guard as the Intake agent (one `agent_run` row per reading); the second client and `try_pdf_extractor.py` are deleted; the try script prints counts only.
- W4 Confirmation check: verdict `not_checked`, an unreadable email update keeps the PDF value and is never `ok`, the price basis is read from the line amount.
- W2 `extract.provider: haiku` in the nightly: built in the pre-flight through the guard, bounded, `readings: v2` only; cloud use in the step counts and the journal.
- Not done: `.env.example` (still names the deleted script); the first real cloud calls (owner's runs); rows A(2) and G (second round).

## Stock in the impact engine (20 Nov 2026, branch `unsupervised-build`, #1)
Analysis, rules from the data, review, then implementation (plans of 20 Nov); choices are in `decisions.md` under 2026-11-20, the shapes in `data-contract.md` B15.
- `STOCK_MODE=off|on` (default off everywhere) and `STOCK_MAX_AGE_DAYS=3`; `impact-run --stock on` (`make impact-run STOCK=on`); the simulation identity records the mode.
- Reader `s05/stock.py`: the balance of the event item in the delayed line's delivery warehouse at the end of the email day, or why it is unknown (seven reasons). Never called with the mode off.
- Engine: the usable stock is one arrival on as_of, with and without the delay. Five columns at the end of `impact_events`; a second accept reason when stock was used. Overdue open demand takes the stock first (R9).
- Runners: the whole-package run, `ContractData`, the predicted pseudo-events and the impact tool (what-if included) pass the same reading. Seven stock invariants on every run, plus "all five null" with the mode off.
- Tools: `stock_and_supply` returns the engine's reading for the delayed line; the `propose_action` trace says "stock on hand N (our estimate, balance of dd/mm/yyyy)", what is left after overdue needs, or "stock unknown: worst case (reason)", in Italian and English.
- Package: `stock_projection` rebuilt for 2025 on the data machine by a script outside the repo, into a new package folder (387,694 rows, 24,999 item × warehouse pairs, 21 warehouses; anchor 31/12/2024, through 31/12/2025). `make contract-check` passes on it.

**Checks with stock off (nothing else moved):** fixtures vs the pre-change code, both arrival modes: 0 rows differ in the four tables. G1 on the live package vs the 18 Nov outputs: 816 events and 100,076 links equal in both modes, the five new columns null. Live link replay: every section the same as round 1. Simulation of 2025 vs the 18 Nov run: 12,706 events the same, 0 changed.

**Measurement: reconstructed stock, our estimate; 2025 events only** (app engine, 318 events, the same package off and on):

| | off | on |
|---|---|---|
| stock known / unknown | - | 254 / 64 (a PO line partly received 55, item mismatch 9) |
| balance positive / zero / negative (counted as 0) | - | 213 / 40 / 1 |
| reduced by overdue demand / all taken by it | - | 138 / 34 |
| events hitting production | 130 | 112 |
| events with customer lines late | 124 | 109 |
| proposals: accept / ask_partial / chase + reconfirm / chase | 188 / 96 / 28 / 6 | 206 / 81 / 28 / 3 |
| production orders flagged late vs not (n) | 11.7% vs 11.3% (2,168 / 18,620) | 13.7% vs 11.2% (1,055 / 19,733) |
| customer lines predicted late vs not (n) | 66.3% vs 33.1% (10,769 / 20,857) | 69.8% vs 33.0% (9,808 / 21,819) |
| event level, customers late: precision / recall | 0.983 / 0.451 | 0.981 / 0.394 |

- 18 events cleared by stock (3 of them share their item and day with another event), 0 newly hit, 32 proposals change. Without the overdue rule 24 would be cleared: the rule puts 6 events back.
- Fewer orders are flagged and the flagged ones are late more often, but the event-level recall falls: stock clears some events whose customers did ship late. Read it as an estimate, not as proof that stock was there.
- Daily-run simulation of 2025 (announced + predicted, 12,706 events): 479 change; High 1,269 → 889, Medium 551 → 915, Low 10,886 → 10,902; accept 11,397 → 11,772.
- Build: 0.02% of the 2025 stock-moving lines are dated by their creation day, 0.48% were edited after their document date (cannot be undone).

**Not done:** the UI line (the API carries the fields); live stock in the nightly (#55); `.env.example` (owner's edit: `STOCK_MODE`, `STOCK_MAX_AGE_DAYS`); issue #1 text (owner posts it); Playwright not run in this session.

## Iadi's frontend in the repo, on the engine and the live data (20 Nov 2026, branch `feat/ui`)
`system/ui` = Iadi's Vite app (her layout, CSS and icons), served by the web at `/ui` behind the login. Three screens on the engine's output: Today, Delay event detail, Orders at risk. Decisions: `decisions.md` (20 Nov). How to run it: `system/ui/README.md`.

- **Imported clean:** shell, icons, stylesheet. The mock data, the hard-coded user, the walkthrough and the retired pages were removed before the first commit (guard: 0 findings on that commit and on the tip).
- **Door:** 7 route handlers under `/api/ui` (me, events, event, links, decisions GET + POST, draft, draft-use), all logic in `src/lib/ui-api.ts`.
- **Served:** `/ui` and its files need a session; strict CSP on `/ui/*`; the HTML is never cached.
- **Screens:** day picker limited to the data, banner (replay / simulation / test data), tabs by the engine's group, "our estimate" and "check the link by hand" marks, impact tree with source and confidence badges, margin per customer line, the API's stock line, decision with reason and log, draft on click with copy / open only.
- **Tests:** `system/ui` Vitest 109 tests (7 files); web Vitest 517 tests, 109 of them new for the door (session, capability, strict bodies, Origin, as_of, error map, the route guard, the stock schema, headers, access); `e2e/ui.spec.ts` 9 tests on the generated fixtures incl. axe with 0 violations on the three screens (light theme).

**Live check, counts only** (API on the live folder, `MACHINE=silver`, `STOCK_MODE=on`, provider fake; web with the bundle at `/ui`; script outside the repo, nothing saved):

| Check | Result |
|---|---|
| store built into the new app folder | chain 92,771; emails 428; email links 816; predictions 70,010 |
| `/ui/meta`, `/ui/events-meta` | 200, 200; `synthetic=false`; export date 31/12/2025; 14 tables |
| `/ui` without / with a session; a bundle file without / with | 307 to the login / 200 with CSP and `no-store`; 307 / 200 |
| `/api/ui/me` | default day = last complete day (31/12/2025); max day = export date |
| today's date / no `as_of` | 422 `after_data` / 400 `bad_as_of` |
| 26/11/2025 | 57 items (announced 11, predicted 46); High 4, Medium 7, Low 46; estimate marks 46; by-hand marks 3 |
| 20/05/2025 | 57 items (9 + 48); High 11, Medium 5, Low 41; estimate marks 54; by-hand marks 6 |
| 16/04/2025 | 59 items (9 + 50); High 4, Medium 1, Low 54; estimate marks 58; by-hand marks 0 |
| the three days vs the agent's `/ui/events` | item count and summary equal on all three |
| event with customers late | 747 links = total; 131 customer lines late = `customer_lines_hit`; stock unknown, with its line |
| event with proposal accept | 41 links; 0 late; stock known, with its line |
| event to check by hand | 0 links; no draft (refused before the email agent runs) |
| one accept | +1 decision row with the session's user; a client actor 400; no Origin 403 |
| time | first day run after an API start 9.4–11.6 s (3 measurements; the web's limit is 10 s); first run of another day 1.8–4.0 s |

**Found on the live data:** the default day (the last complete day) has 0 items, so Today opens empty and the planner picks a day; the first call after an API start can time out once (retry works).

**Full e2e run (both passes, generated fixtures):** 44 passed, 5 skipped, 2 failed. The 2 are older tests, not touched by this branch (`demo.spec.ts:78`, `events.spec.ts:160`): they count audit rows by the bare event id, and since 16 Nov a decision is stored under the stable event key. To fix in those specs.

**Not done:** Customer deliveries and the assistant inside the SPA (S1, S2: links to the web app); dark theme; search box; mode switch; confirmations (#53); the compose stack on the live folder was not started (the web image was built and holds the bundle).


**20 Nov, fixes:** the 2 e2e failures were pre-existing on `unsupervised-build` (tests counted by the bare event id) and are fixed; e2e 46 passed, 5 skipped + scoping 3 passed. Today opens on the last day with items (live: 30/12/2025, 4 items). The engine is built at API start: on the live data the first day call answers in 0.0 s once warm, `/api/ui/me` waits ≤ ~9 s right after a start (30 s limit). Live smoke 71/71.

**20 Nov, the whole app in Iadi's UI (`feat/ui`):** `system/ui` at `/ui` is the only frontend. New in the SPA: Customer deliveries (engine links by customer line, new agent endpoint `GET /ui/customer-impact`), the assistant panel on the event, Settings (users, roles, supplier assignments), the simulation band with the clock, sign-out; navigation and data by role (sales: Customer deliveries only, refused server-side elsewhere). Login, session-ended and forbidden pages in the same look. The old `system/web` screens are removed and their URLs redirect to `/ui`. Checks: see `plans_2026-11-20/ui/03-implementation.md` "Whole app in Iadi's UI".

**20 Nov, live data connected (`feat/ui`):** the live folder now holds `email_bodies` (35,607 emails with text), `supplier_profile` (78 suppliers, derived, our estimate), the item reference (88,906 descriptions), the full mailbox for the read model (35,827 emails) and copies of our stores (35,827 messages, 4,728 readings). The event page shows the supplier's email (on click, `SHOW_EMAIL_TEXT=true` on the live setup only), item descriptions on every screen with items, Cyberplan's proposal beside our estimate (new `GET /ui/events/{key}/mrp`, as_of-safe), and customer-line counts from the server; Settings changes roles (audit-logged). Events stay silver's 816. Decisions: `decisions.md` (20 Nov, "Live data connected"). Checks and smoke counts: `plans_2026-11-20/ui/03-implementation.md` "Live data connected".

**24 Nov, Iadi's new front end on the engine (`feat/ui-iadi-v2`):** her 19 Nov repo is `system/ui`: her stylesheets, components and pages (Supplier follow-up with the case beside the list and her heron assistant, Orders at risk, Supplier analysis) on our `/api/ui/*` through an adapter (`src/api/adapt.ts`); Customer deliveries, Settings and the simulation band in her look; sign-in in her LoginScreen look with the real form. New agent endpoints `GET /ui/day-decisions` (her tabs from the decision log) and `GET /ui/suppliers` (from the supplier-analysis work). Hidden in the live app: confirmations, the bell, Time pass / Reset, scripted answers, mock data. Checks: agent tests, UI 160 tests, web 305, e2e 28 + scoping 3, live smoke 163 checks all ok. Decisions: `decisions.md` (24 Nov, "Iadi's new front end").

## Order confirmations, step 2e: fixes after the test on 35 real documents (20 Nov 2026, branch `feat/confirmations-fixes`)
- From the test: order numbers with a thousands dot read wrong, lines skipped in long documents, Innova purchase orders and printed emails taken as confirmations, Innova codes in odd forms, unknown reference labels, "TH" units, "pick up" dates. Fixed in `steps/confirmations/`: thousands dot in `parse_order_ref`, normalized label table (customer first), `innova_code` with drawing suffix and evidence fallback, `doc_type` innova_purchase_order / email with `usable` / `unusable_reason`, the deterministic lines check against the PDF text (`lines_check`, `missing_codes`) with one retry, thousands unit, prompt `conf-v5`; the script prints the new checks as counts.
- Tests: confirmation, guard and Anthropic tests green (350), `make lint` Python part and `make step-docs-check` green. Not run in this step: PARITY and the full `make test` (to run before these fixes go into the PR); the web lint (pnpm not installed on this shell).
- To do: re-run the script on the 35 documents with conf-v5 (after the consent guard), and look at how often `codes_missing` is a false alarm.

## Order confirmations, step 2f: values check against the PDF, standing orders, scans (21 Nov 2026, branch `feat/confirmations-fixes`)
- Re-reading 35 real documents with conf-v5: 698 of 699 values are in the PDF; one Innova code had an invented suffix. Fixed in code (prompt unchanged): every line value must be written in the PDF's raw text (`not_in_pdf`; invented code suffix → the base written; invented code → dropped; any other invented value → document not usable), "ordine aperto" and similar labels discarded before the choice, scans not usable (`no_text`). The script prints the count of values not in the PDF.

## Order confirmations, step 2g: long answers (21 Nov 2026, branch `feat/confirmations-fixes`)
- A long confirmation (~42 lines) failed with `PdfExtractionError` and no tokens: probably cut at `max_tokens` 8192. Now: `error_type` says the reason (max_tokens / refusal / no_tool_use) and tokens are kept; `max_tokens` 16000 (Haiku 5.5 allows 128K, Models overview); evidence at most 160 characters; one retry after a cut answer asking for short evidence; `lines_check = "not_checked"` when the reading failed.
- Tests: confirmation, Anthropic and guard tests green (392), `make lint` (Python and web) and `make step-docs-check` green. PARITY and the full `make test` are left for the second PR.
- To do: re-run the long confirmation with `--timeout 300` and look at output tokens and the number of lines.

## Confirmation bridge (23 Nov 2026, branch `feat/confirmation-bridge`, from `unsupervised-build`)
- `steps/s03_po_line/confirmation_bridge.py`: from a reading to `check_confirmation`, per document (checked / to_check / not_confirmation), order found through `PackageIndex` (app) or the ERP Parquet tables (manual test), delivery date through `arrival_date`. The try script gets `--check --erp-parquet`. Nothing of the check, verify, link, arrival or provider changed.
- Tests: 35 new (bridge table, sources, script). Full `make test-agent`: 3562 passed, 1 failed (the real-data guard on the synthetic 8-digit accounts of the new test, fixed by using non-account codes; the affected files then rerun: 304 passed). In the `-k confirmation` subset one existing test (`test_without_out_no_reading_is_written`) fails, also without these changes (it passes alone and in the full suite); `make lint` and `make step-docs-check` green; PARITY in 4 modes, impact tables byte-identical to `unsupervised-build`.
- To do: first run on the real export (discount reading counts), the ERP header key names, the 30 + 30 → 60 case in the check.

## Confirmation bridge: fixes after the first real run (23 Nov 2026, branch `feat/confirmation-bridge`)
- First real run on 19 documents: three errors of ours fixed. A reference without a series takes the blank series first (`series_assumed` when only another one exists); one confirmed line against one PO line with different codes is paired (`paired_single_line`), except two different Innova codes (a wrong item); a date written with a time is found by its value in the PDF text.
- Tests: confirmation, bridge, check, verify, CLI and guard tests green through `make` (679); `make lint` and `make step-docs-check` green. No PARITY: the engine is not touched.

## Confirmation bridge: the same order number in two years (23 Nov 2026, branch `feat/confirmation-bridge`)
- Several candidate orders are now chosen by the confirmed items (`order_by_items`), a tie by the document's year (`order_by_document_year`); no item in common stays `po_ambiguous`. Bridge tests green (50); `make lint` and `make step-docs-check` green.

## Simulation runtime (24 Nov 2026, #51, branch `perf/simulation-runtime`)
- Profile of one simulated day on the live data (aggregates; the machine was shared, load 8–40): export source, per process ≈ 1 s open + 6–13 s engine tables for all 816 events once, then ≈ 0.6–1.3 s per day (half of it the engine on the day's ~50 predicted lines, ~15% `statistics.mean` in `supplier_history`, the rest ~100 small DuckDB reads). Store source, mid-2025, per day: the reader 9.6 s (one query per read email: 3.4 s of 3.9 s), the builder over every email sent by then 24 s (regexes 13.6 s, catalogue fixes 4.2 s), contract check 2 s, reopening the package 2.8 s, the engine on every event again 6–18 s, the day 3 s. So the store source grew with the year; 40 min a year and more.
- Done: days in a process pool (`--workers`, `SIM_WORKERS`, default min(4, CPUs − 1)), the parent writes in day order; store days keep the open package (`reload_delay_events`, engine only on new event rows), the linking index, the regex matches and the stored lines; `mean` → `sum/len`. New `GET /ui/day-status` and "Computing this day…" in `system/ui` (polls every second, 3 min max) instead of the web's 10 s timeout; cached package and runs read without the lock.
- Timings on the live data (scratch sim folders, never `current`):

| run | before (dev `ad8acf4`, serial) | after |
|---|---|---|
| export, full 2025 (365 days) | 268 s | 141 s with 4 workers (220 s at load ≈ 40) |
| store, 3 days (Jun 2–4) | 105 s | 36 s serial |
| store, one day (cold process) | 21 s (Mar) / 31 s (Nov) | first day still pays the full build |
| store, full 2025 | ≈ 2.5 h (365 × 20–31 s, estimated from single days) | 664 s (11 min) with 4 workers |

- Same results: export full year, old serial vs new 4 workers: 730 of 730 day and digest files equal (sim_id aside); rerun with 4 workers: all files and the log identical. Store: 3 days old vs new equal; old single days (Mar 3, Nov 3) equal to the new full-year run.
- Left: the engine's event-independent temp tables are rebuilt per day (~0.15 s of a day); a per-day cost of the store builder still grows with the mail (now ≈ 9 CPU-s per day on average); the day stepper / Time pass in the new UI.
- Checks (24 Nov, under the shared test lock): `make test` → lint and step-docs-check green, agent 3646 passed / 2 skipped (coverage 97.75%); then web 311 passed, UI 165 passed; `make test-e2e` main pass 29 passed / 2 skipped (the new "Computing this day…" spec included). The scoping pass (3 specs) passed on its own run; inside `make test-e2e` its `next dev` start was stopped twice by Next.js's own upgrade notice (an environment issue, not a test failure). The e2e agent now pins the cloud agents off (the developer's `.env` made the draft test pick the cloud email agent).

## Thread context, the second reading (24 Nov 2026, branch `feat/intake-thread-context`, overnight, #57)
- `steps/s02_delay_event/thread_context.py` (trigger, prompt `v3ctx` / `v3pdfctx`, the date rule) wired into `extract.py` behind `extract.thread_context.enabled` (default off); the runner builds the Haiku provider through the cloud guard (`thread_context_provider`, agent `intake`). Second readings go to the readings store under their own key; the first reading and the events step are unchanged.
- Tests: `tests/test_thread_context.py` (40: trigger table, date-rule table, prompt layout, run_extract with scripted providers, refused guard, provider down, an error around the pass, config, runner guard). Full `make test-agent`: 3649 passed, 2 skipped, coverage 97.75%; Python lint/mypy and `make step-docs-check` green. Web/UI tests not run (no web change).
- Not run: any real email (no LLM calls tonight). To do: the measurement on the 300 set (nightly.md §3), then decide whether the events step uses the second reading (first reading, else the context one).

## Confirmations wired into the nightly, and the Confirmations list (24 Nov 2026, overnight, branch `feat/confirmations-nightly-ui`, from `dev`)
- Nightly step `confirmations` (section `confirmations:`, needs `stores.root`): stored confirmation readings of emails sent by as_of → `confirmation_bridge.check_reading` against the night's PO lines (lines ordered after the email left out) → `confirmations.duckdb` `confirmation_checks`, insert-only, versioned (`CHECK_VERSION`). No LLM call. CLI `innova-agent confirmations import-reading | check | seed-synthetic`. Docs: `nightly.md` §3c.
- Agent `GET /ui/confirmations` (CONFIRMATIONS_STORE, machine lock), web `/api/ui/confirmations` (screen `confirmations`, planner roles), system/ui page Confirmations: tabs Mismatched / To check / Matched, per row PO, supplier, received day, what differs with PO → confirmation values, status.
- Live run (data machine, scratch store, counts only): no confirmation reading is stored anywhere yet, so 0 documents checked; the live readings store (v3) classes 1,263 emails as `order_confirmation` sent by the package's export date, all 1,263 still without a PDF reading.
- To do: store the reader's readings (import the reader files, or run the reader as a night step once its cost is agreed); a planner decision on a confirmation; Jacopo's open questions on #65 (3-day differences, ERP final quantities).

## Confirmations: suggested reply (27 Nov 2026, branch `feat/confirmation-reply`, from `dev`)
- Reply plan per confirmation (asks, urgency, one why line per rule) from the stored check plus, for a later date, the engine on that PO line as of the email day; the Email agent drafts a short reply (IT/EN, supplier's language) with the delay draft's checks and a numbers check against the plan. Agent `GET /ui/confirmations/{id}/reply`, `POST .../reply-use`; web proxy routes; Confirmations page: "Suggested reply" per row with the why lines and the draft card (copy, open in mail, mark as sent).
- Live sanity (data machine package of 20 Nov + the 27 Nov confirmations store, fake provider, counts only): 15 listed documents (5 mismatched, 8 to check, 2 matched; 29 not confirmations); 11 replies drafted, 4 nothing to reply. Asks: which order 6, accept 2, check lines 2, correct quantity 2, partial by date 1. Date differences: 3 lines in 3 documents, the engine ran on all 3: 1 hits production and customers (partial), 2 accept.
- To run by the owner: the reply with the real Haiku provider (`AGENT_EMAIL_PROVIDER=haiku`, consent set) on a few documents, to check the rewording keeps every number (else the template is shown, `fallback_reason` says why).

## T2 on the live data, numbers register 25 Nov, planner test prep (24 Nov 2026, branch `docs/evidence-register-t2`, from dev `ad8acf4`; overnight)
- #7: `time_terms` (13 families) and `item_master.ar_famprod` built on the data machine into a view of the live package; `contract-check` OK (real). Engine off / median / p80 x announced / risk on the 816 events (stock off): T2 reaches 99.8% of links with a customer slack; distinct customer lines late (announced) 5,654 / 6,072 / 6,676; events whose proposal changes vs off 3 / 9 (risk 5 / 17); allocation, cover and hit unchanged; off = the run without the table (PARITY). Line backtest off -> median: precision 64.4% -> 54.6%, recall 55.6% -> 88.7%. Report on the data machine (`eval_2026-11-24/t2/report.md`).
- #2 / #14: customer date sensitivity (on time: d_original 30.8%, d_requested 48.9%, d_confirmed 77.4%, d_due 61.9%; engine customer lines late 5,654 vs 3,350 with d_confirmed), labelled sensitivity.
- #14: `docs/evidence/numbers-register-2026-11-25.md` (masked copy of the data machine's new register): rows for the 300-email evaluation, Haiku vs silver on the 100 most impactful emails, T2, the live replay gates (#49), value (placeholder, #22), customer date sensitivity; placeholder rows for Haiku vs Qwen 300, LightGBM, the planner test.
- #15: `docs/evidence/planner-test-script.md` (tasks, timing, decisions vs proposal, results template). Value report marks placeholder costs (`source` key in the costs YAML, tests in `test_evidence_sims.py`). Draft email to Innova (costs, test slot) left on the data machine for Munir, not sent.
- Tests: full agent pytest exit 0 (coverage 97.8%), `test_evidence_sims.py` 41 passed, ruff / format / mypy clean, `make step-docs-check` green, real-data guard ok. Not run: web / UI Vitest and e2e (no web or UI file changed; e2e needs the Docker stack, left untouched).

## Planner-case rules in the engine (25 Nov 2026, branch `feat/engine-planner-fixes`, from `overnight/2026-11-25`)
- New settings (data-contract B16, decisions 25 Nov): `PAST_DUE_DEMAND` (app default `separate`), `OVERDUE_SUPPLY` (app default `at_as_of`), `NEED_DATE_BASIS` (default `completion_minus_1`; `production_start` unavailable: no stable planned start in the export), `SHIP_DAYS_BY_SUPPLIER` setting; new columns `impact_links.already_short`, `impact_events.already_short_demands / already_short_qty / accept_until`. `impact-run` takes `--past-due-demand`, `--overdue-supply`, `--need-date-basis`.
- UI (Supplier follow-up, opened case): "already short at this date, not caused by this delay" as its own line under the impact counts; "accept until X" next to an `accept` proposal.
- Tests: `test_planner_rules.py` (table-driven cases per rule, a day-by-day scan for accept_until, whole fixture runs: parity values equal the default run, invariants hold under every new setting, production_start on a package with the column and refused without it); UI tests for both lines.
- Planner cases: 11/19 (parity) → 13/19 joint, 14/19 native with the new defaults; always-accept 12/19. 816 events: 128 proposals change, customer lines late 8,786 → 4,998.
- Left: the planner-reject items are still missed (4/7 flagged); a stable planned start from silver; per-supplier ship days values; stock on in the app (15/19 in the sensitivity run).

## Linking fixes from the dev set (25 Nov 2026, branch `feat/linking-fixes`, from `overnight/2026-11-25`)
- Delay-event builder: confirmed date fallback, stale residual lines ranked last, a supplier's dated solicitation kept, sister lines ranked by the last earlier promise with a tie capped at medium (all on, each a `LinkingConfig` setting); deterministic reading fixes `text_items` and `quoted_reader` in `steps/s03_po_line/reading_fixes.py` (off by default).
- Dev set (41 checked emails, answer key v2): correct events 19 → 22 (silver v3 readings), 20 → 24 (best no-LLM readings). Live events 1,136 → 1,263; the quoted reader would add 732 more (why it stays off).
- Tests: `test_linking_fixes.py`, `test_reading_fixes.py` (table-driven, invented codes); link-replay fixture pins the solicitation rule off for its parity numbers.
- To do: a person checks the 20-event sample and the sister-line pairs; then decide on `quoted_reader` and on confirming quoted dates.

## Multi-item reading fix and shared Message-IDs (26 Nov 2026, branch `feat/linking-fixes`)
- `multi_items` in `steps/s03_po_line/reading_fixes.py` (off by default; `multi_items_max_items` 4, `multi_items_require_value` on): one reading line per item a forwarded / quoted / multi-item email names. Planner cases (branch, no LLM): link 5 → 11, event 3 → 7 of 19; live events +70 (8 items: +109). Prototype verdict 3 → 5 of 19; the verdict stage was not rerun on the branch (see the 26 Nov decision).
- Mail store and extract keep messages that reuse another's Message-ID (distinct id, first copy's id unchanged, true duplicates still deduped); a reply to a shared id resolves to the copy it answers. No schema change.
- Tests: `test_reading_fixes.py` (multi_items cases), `test_shared_message_ids.py`, a shared-id night in `test_nightly_stores.py` (table-driven, invented codes).
- To do: a person checks a sample of `multi_items` events before it is turned on; a live mbox import to confirm the 1,709 messages are kept.

## Dates confirmed in the quoted / forwarded part (27 Nov 2026, branch `feat/linking-fixes`)
- `linking.quoted_dates` (on): a date found only in the email's quoted / forwarded blocks confirms a line when the new part and own PDFs do not (`explicit_quoted`, or `confirmed_quoted` when the block's writer is unknown; never an Innova block). `llm_v3.quoted_blocks`, `clean.date_status`, builder and extract step. Part A writes both as `explicit`.
- Dev set correct events 25 → 29 of 41; planner cases end to end 7 → 9 of 19 (parity), 10 (new defaults); live events +2.9 % (silver v3 readings).
- Tests: `test_quoted_dates.py` (blocks and sides, precedence, builder setting, contract value; table-driven, invented codes), `test_reading_fixes.py` updated (the quoted reader's date now confirms).
- To do: a person checks a sample of `confirmed_quoted` events; a Part B column if the UI should show the mark.

## Sister lines: the line the announcement pushes out (27 Nov 2026, branch `feat/linking-fixes`)
- `linking.sister_pushed` (on) in `steps/s03_po_line/link.py`: after the quantity match, a sister line whose current promise (last earlier promise, else original date) is before the new date ranks first; stale lines and pull-ins excluded; ties stay medium.
- Dev set correct events 29 → 30 of 41 (v4item readings), 25 → 25 (best no-LLM); planner cases 9 → 10 of 19 (new engine defaults, stock on); live event count unchanged, 20–21 events on another PO line.
- Tests: `test_linking_fixes.py` (sister cases for the pushed rule, the setting, quantity first, stale, pull-in, no new date; a builder case with an earlier promise; invented codes).
- To do: planner case 8.2 (two pushed sisters, the overdue one wins); a person checks a sample of the re-pointed live events.

## Misfiled dates (27 Nov 2026, branch `feat/linking-fixes`)
- `linking.misfiled_dates` (on): `reading_fixes.misfiled_new_date` + the builder's guard (`delay_events._after_promise`): a supplier's "solicitation" line with only a future old date takes it as the new date when confirmed and after the linked line's current promise.
- Dev set correct events 30 → 31 of 41 (v4item readings); planner cases 10 → 10 of 19 (new engine defaults, stock on); live events +7 (9 added, 2 moved).
- Tests: `test_linking_fixes.py` (unit table for the move; builder table: moved, setting off, not written, equal / before the original, before an earlier promise, own domain; invented codes).

## Load lines (27 Nov 2026, branch `feat/linking-fixes`)
- `linking.load_lines` (off) in `delay_events._load_lines`: a line event whose quantity equals the item's open total on its order links every such line; splits spread with a per-line cap.
- Dev set 31 → 31 of 41; planner cases 10 → 10 of 19 (case 13.0 linked on both lines, engine still accept); live +27 events when on.
- Tests: `test_linking_fixes.py` (load, setting off, quantity not the load, received line, split spread, single-line caps; invented codes).

## Quoted sender (27 Nov 2026, branch `feat/linking-fixes`)
- `linking.quoted_sender` (off): `sender_map.quoted_sender_keys` + `delay_events._quoted_sender`: mail without a supplier account ranks candidates with the quoted message's sender's accounts (picks capped at medium).
- Diagnosis of case 11 and D10 in decisions.md: own-mail reading (case 11) and a spread sender with an undated reading (D10); the supplier-group rule would not change either.
- Dev set 31 → 31 of 41; planner cases 10 → 10 of 19 (case 11 now at the right supplier, wrong line); live +3 events when on.
- Tests: `test_linking_fixes.py` (keys: domain, pattern, own block skipped, order and repeats, no address; builder: own reply, off, unknown quoted sender, mapped sender wins, forwarder keeps its role; invented codes, example domains).

## Stock always (27 Nov 2026, branch `feat/stock-always`, from `feat/engine-planner-fixes`)
- `STOCK_MODE` default `on` everywhere (engine, app, compose); `off` kept for parity runs (now explicit in those tests).
- New settings `STOCK_OVERLAP` (net), `STOCK_ITEM` (po_line), `STOCK_BACKFILL` (on); new `impact_events` columns `stock_overlap_qty`, `stock_basis`; optional `stock_projection.source`.
- `innova-agent stock-backfill`: copies a data folder with the stock rolled back before the anchor (forward check 387,694 / 387,694 rows equal on the live data); new package `app_live_2026-11-27_stock2024/data`, `contract-check` OK.
- 816 live events: stock known 254 → 315 (new rules) → 809 (backfilled package); 7 still unknown (warehouse not counted / no row). Proposals accept 635 → 696, ask_partial 142 → 95. Planner cases 9/19 with stock on (10/19 off).
- Not done: a `po_receipts` table for an exact open quantity; the web UI shows `stock_basis` only through the trace line; `.env.example` (owner's edit: `STOCK_MODE=on`, `STOCK_OVERLAP`, `STOCK_ITEM`, `STOCK_BACKFILL`).
- Follow-up (live-readiness audit): stock age in Italian working days (`STOCK_MAX_AGE_BASIS`), overdue component demand limited to 180 days (`STOCK_OVERDUE_MAX_DAYS`), overdue open PO supply limited to 60 days past its date (`OVERDUE_SUPPLY_MAX_DAYS`), today-mode netting of the delayed line with a known short receipt. 816 events: accept 696 → 693, High 106 → 109; planner cases 9/19.

## Live readiness audit (27 Nov 2026, branch `feat/engine-live-readiness`, from `feat/engine-planner-fixes`)
- `docs/reference/live-readiness.md`: invariants, determinism, "today" mode, contract robustness, seams, performance and the go-live checklist (aggregates only). Verdict: ready with fixes.
- Real package, app defaults with stock on: `run_reference` on all 816 events passed every invariant, and two runs were equal value for value (16 s, 1.9 GB). The daily run on 52 Mondays plus the export date had 0 invariant failures and 0 non-deterministic days (cold 10.3 s, warm ≤ 3.2 s). A stress test with 6,220 open lines as events on the export date: 24 s, 4.4 GB, invariants pass.
- Contract check (`tests/test_contract_live.py`) now fails loudly on: dates outside 1900-2100, negative quantities, Cyberplan / BOM text dates and numbers that do not parse, customer lines with no due date, and empty core tables. It warns about stale or empty Cyberplan / stock / risk feeds (`stale_feeds` in the nightly log, printed by `contract-check`). The real package passes all of these.
- Open: questions for Innova IT (`closed_flag` meaning and open qty, a stock view, planned start, Cyberplan cadence, unit factors, a SELECT-only login), the live banner and stale-data warning in the UI, an age limit for long-overdue open PO lines, and stock items for `feat/stock-always`.

## Integration (27 Nov 2026, branch `integration/2026-11-27`, from `dev`)
- Merged (`--no-ff`, in order): `overnight/2026-11-25`, `feat/engine-planner-fixes`, `feat/linking-fixes`, `feat/stock-always`, `feat/engine-live-readiness`. Conflicts only in docs: decisions / progress keep both sides; generated pages (`docs/file-index.md`, `docs/system-map.md`, step READMEs) regenerated with `make step-docs`. No code conflict.
- Test fix: an autouse fixture restores the root logger after each test (`configure_logging` from a CLI test left a handler on a closed capture stream; `test_without_out_no_reading_is_written` failed after such a test).
- Live banner: `APP_MODE=live` (default `replay`) → "Live data, updated {date} at {time}" and a warning when the export is more than `LIVE_STALE_WORKDAYS` (1) Italian working days old or a feed is stale (`/ui/events-meta` → `live`). EN + IT.
- Re-score (new defaults + stock on, package `app_live_2026-11-27_stock2024`, outputs in `Innova_Work/eval_integration_2026-11-27/`): 816 events accept / ask_partial / chase / chase_and_reconfirm 693 / 96 / 14 / 13, urgency High / Medium / Low 109 / 14 / 693 (without the supplier-score rule), stock known 809; planner cases 10/19 (link 16, event 13); dev set 31/41 (`event_ok`, v4item readings, gold_v2).
## Eval cases with stock on (28 Nov 2026, branch `feat/cases-stock-on`, from `integration/2026-11-27`)
- `system/evals/delay_cases.jsonl` regenerated with `STOCK_MODE=on` (app default); the old stock-off file kept as `delay_cases_stock_off.jsonl`, both checked by `test_pipeline_cases.py` (parametrized on the mode) and written by `make eval-cases`.
- Generator: zero free stock for the items of `forwarder_eta`, `ship_date`, `risk_predicted`, `bom_version`, `unit_mismatch` (set after the random draw; no other item moves). With stock on, 18 of 20 cases equal the stock-off file; `stock_covered` becomes the stock-covers case (accept, 0 hits), `ask_partial` hits 1 customer line instead of 2.
- New check `test_case_reads_its_stock`: the stock cases and the 5 zero-stock cases compared on vs off.
- Flaky fix: the backtest `proposals` count and the links `confidence` count order ties by name (a 17 / 17 tie made `test_perf_equality[normal-risk]` fail about 1 run in 3).

## Mail listener: each email processed as it arrives (27 Nov 2026, branch `feat/mail-listener`, from `dev`)
- `innova-agent listen --source folder|mbox --path … --root … [--once] [--triage-only]`: per new email, store (idempotent arrival key), triage rules (delay / confirmation / other / unsure), v3 reading, this email's delay events, confirmation reader + check; retries with backoff, dead letters. Gmail / IMAP sources are config stubs (no credentials, no network). Design, mailbox and ERP-freshness options: `docs/reference/mail-listener.md`.
- API: with `LISTENER_ROOT`, Today runs the engine for the listener's new events only and drops the cached runs of the days that gained one (no restart); `GET /ui/arrivals`; `CONFIRMATIONS_STORE` can point at the listener's store. UI: a New / Nuovo mark on Supplier follow-up and Confirmations rows. Compose: `compose.listener.yaml`, profile `listener`, off.
- Tests: 49 listener tests (triage table, sources, idempotency, ordering, retry → dead letter, end to end on the synthetic package: a dropped delay .eml → a new Today item, a confirmation .eml with a generated PDF → a Confirmations row); UI 201 and web 333 Vitest green; `make lint` parts green.
- Real-history check, rules only, no LLM (mbox replay 3-30 Mar 2025, counts only, scratch stores in `Innova_Work/listener_2026-11-27/`): 1,457 messages (45 copies already seen). Own domain 976, no signal 252 → **other 1,228**; **confirmation 136** (subject 67, PDF 58, body + PDF 11); **delay 3** (delay words 2, delay + confirmation 1); **unsure 90** (known supplier with a date or order 78, thread follow-up 12) → would go to the LLM reading.
- To check: the delay words catch very few emails (3 in four weeks, against ~34 delay events a month in silver's two years): most delays seem to arrive inside confirmations or replies (unsure). Compare the rule kinds with the v3 event types of the same emails before relying on them; the live mailbox connection (Gmail API) and the hourly ERP export are the go-live steps.

## Mail listener fixes from the live test (28 Nov 2026, branch `fix/listener-overlay`, from `integration/2026-11-27`)
- A second listener event on a day that already had one now drops that day's cached run (it showed only after a restart).
- Replayed mail is one Today row: the listener publishes a `message_key` (hash of the Message-ID) per event; the API leaves the email to the package when the package's new optional `email_ids` table (contract B17) maps one of its emails, sent the same day, to that key. The synthetic package writes the table; silver / the nightly still have to export it.
- A rule-triaged delay whose confident reading says it is no delay nor confirmation, with no event and no document, is `other` (not highlighted, no New mark without a row). An event or a document always keeps the highlight.
- Tests (table-driven, synthetic package, scripted provider): `test_sync_runs_drops_the_days_whose_events_changed` (3 cases), `test_a_second_delay_on_the_same_day_appears_without_a_restart`, `test_a_replayed_package_email_is_one_today_row` (3 cases), `test_a_rule_delay_takes_the_reading_only_when_nothing_came_of_it` (7 cases).

## PDF reading of order confirmations (28 Nov 2026, branch `feat/pdf-reading`, from `dev`)
- Question: "are we reading the PDFs, no invented data?" Answer in `docs/reference/pdf-reading-plan.md` (plan, per-iteration table, where it plateaus).
- **Verdict:** a confirmation is `matched` only when quantity, price and date of every paired line were compared; otherwise the new verdict `to_check` (list section "To check", own reason text EN/IT). `CHECK_VERSION` `check-v2`.
- **Grounding:** every value the reader returns (line values, order references, document number and date) is looked up in the PDF's own text layer as a whole token or the same value written another way; what is not there is flagged `not_in_pdf` and never compared; `values_returned` / `values_ungrounded` per document.
- **Reading:** the text layer is sent with the PDFs (prompt `conf-v6`), repeated page headers are one document, a text layer not in reading order counts as a scan. `temperature: 0` is refused by Haiku 5.5 (400).
- **Two readings** (`steps/confirmations/consensus.py`): compared field by field, opt-in, off.
- Measured on real PDFs, 3 readings per email, counts only. First set (30 emails): baseline stability 94.8 % dev / 95.3 % held-out, 4 of 7 `matched` with a key value not compared; now 99.3 % / 97.4 %, grounding 98.0 % / 99.3 %, 0 such `matched`. Mailbox sample (60 more emails by the triage rules, 45 held-out): stability 95.9 %, grounding 99.5 %, 0 such `matched`; 40 of 45 emails with the same verdicts in all 3 readings. Mailbox counts by the rules: 3,257 confirmation and 260 delay emails in 2024-2025; 2,908 with PDFs the reader would send (3,317 PDFs, 8 without a text layer).
- Still open: which code is the item and how many lines a table has differ between readings on some documents (delay notices most); a bigger model and the second reading are proposals for the team.
- Tests: `test_confirmations_grounding.py` (86, table-driven: numbers, dates, codes, order numbers, reader, verdict path, prompt, merge), `test_confirmations_consensus.py` (26), `test_confirmation_check.py` verdict-safety table (+15); fake extractor only.


## Connections: ERP database from the UI, Gmail through OAuth (28 Nov 2026, branch `feat/connections`, from `dev`)
- Owner's decision (decisions.md, 28 Nov): the ERP database is configured from Settings and used only by the export job; Gmail is connected through Google OAuth, `gmail.readonly` only. Setup and design: `docs/reference/connections.md`.
- **Settings > Connections** (admin, IT/EN): ERP card (engine, host, port, database, read-only login, write-only password, TLS, read-only confirmation, output folder, schedule, Test connection, Run export now, last run with unmapped tables) and Gmail card (client ID, write-only client secret, redirect URI to copy, Connect / Disconnect, connected account, last sync).
- **Secret store:** migration 0007 (`connections`, `connection_oauth_state`; `innova_app` grants exact), Fernet with `CONNECTIONS_KEY` (env only); without it nothing is saved. Every save, test, export and consent writes one audit row without values.
- **ERP export job:** reads the mapped views read-only into a package under `ERP_EXPORT_ROOT` (nightly layout, contract check, atomic `current`); `innova-agent connections export [--if-due]` for cron. **All ERP tables are still `todo`** in `system/agent/config/erp_export_map.yaml`: a run reports them unmapped and does not connect.
- **Gmail source:** `innova-agent listen --source gmail` (history poll, raw RFC 822, attachments included); OAuth code + PKCE, state single use and bound to the admin and the browser; a broader grant is refused and revoked.
- New dependency: `pymssql` (SQL Server driver, self-contained wheels); `cryptography` made direct (was already installed).
- Tests (agent on a scratch Postgres 16, web/ui Vitest, e2e on the same DB): pytest 4,461 passed, 3 skipped, coverage 97.09 % (new: `test_connections_api.py` 13, `test_connections_erp.py` 35, `test_gmail_source.py` 13 test cases); web Vitest 378; UI Vitest 229; Playwright 31 + 3 (scoping) passed, 2 skipped. Google is mocked everywhere (conftest guard on the Google hosts); the ERP is the test Postgres.
- Not tried against real systems: Google consent and tokens, Gmail on a real mailbox, a SQL Server login / TLS. To do by the owner: generate `CONNECTIONS_KEY`, create the OAuth client (redirect URI from Settings), set `ERP_EXPORT_ROOT`, get the SELECT-only ERP login and agree the views to fill the table map.

## Backtest H2 2025: alerts, event level and strict date errors (29 Nov 2026, branch `feat/backtest-date-error`, from `dev` `4175d47`)
Live package `app_live_2026-11-27_stock2024`, app defaults (stock on, new defaults; `time_terms` is not in this package, so T2 = 0 and the margin is the plain slack), announced arrival mode, no LLM. Aggregates only; the real cases are in an owner-only folder outside git.
- New: `innova-agent evidence dates` (`evidence/dates.py`, `tests/test_evidence_dates.py`): replays the daily run on each announced event's email day and compares our dates with the ERP's, **strict**: error = actual − predicted in days, only 0 is a match. PO arrival = the engine's arrival (announced + 3 calendar ship days for a ship date, later part of a split, never before the email day) vs `d_received`; production = `new_completion` vs `d_completed`; customer line = `customer_due − customer_slack` (= new completion + T2; BOM: due + delay days + T2) vs `d_shipped`, plus the UI's "expected" (latest `new_completion`). Censored: no actual date at export, or predicted within 30 days of the export or after it. Actual dates score only (hindsight test).
- Runs: `evidence replay` 1 Jul – 31 Dec 2025, step 1 (132 working days): 224 s; `evidence dates` H2: 21 s, full 2025: 23 s.

**Replay (step 1):** alerts per day announced 1.16 (p90 4), predicted 45.2, all 46.4 (p90 53). Precision announced 77.8 % (n 153, CI 70.6–83.6), High 88.9 % (n 18, 67.2–96.9); predicted 74.9 % (n 5,970), High 77.9 % (n 213); all 75.0 % (n 6,123), High 78.8 % (n 231). Warning days p25/p50/p75: announced 4/6/12, predicted 4/8/14, all 4/7/13. Truly-late customer lines due in the window 10,578: caught by announced only 4.8 %, predicted only 3.1 %, both 1.3 %, neither 90.8 %.

**Event level, customers late (> 7 d):**

| | 2025, 20 Nov table (stock on, old defaults) | 2025, today's dev | H2 2025, today's dev |
|---|---|---|---|
| events / with customer lines late | 318 / 109 | 318 / 42 | 153 / 18 |
| TP / FP / FN / TN | - | 40 / 1 / 224 / 12 | 16 / 1 / 103 / 4 |
| precision | 0.981 | 0.976 (CI 0.87–1.00) | 0.941 (CI 0.73–0.99) |
| recall | 0.394 | 0.152 | 0.134 |
| customer lines predicted late vs not: share shipped late | 69.8 % vs 33.0 % | 73.1 % vs 33.5 % | 76.4 % vs 32.7 % |
| production orders flagged vs not: share > 7 d late | 13.7 % vs 11.2 % | 11.3 % vs 11.3 % | 11.5 % vs 12.4 % |
| stock known | 254 / 318 | 314 / 318 | 152 / 153 |

The whole-package engine and the daily replay give the same confusion table. Recall fell because fewer events hit customers: stock known on almost every event (backfill, overlap net), past-due demand kept apart (already short), overdue supply at as_of and the 60-day limit. Leaving the already-short lines out of the truth moves recall only to 0.163 (2025) / 0.151 (H2).

**Strict date errors, H2 2025** (error = actual − predicted; > 0 = later than we said):

| | n scored | censored (no actual / near export) | exact | signed median | abs mean / p50 / p75 / p90 | ≤1 / ≤3 / ≤7 d |
|---|---|---|---|---|---|---|
| PO arrival, our arrival | 109 | 4 / 40 | 27.5 % (20.0–36.6) | 0 | 4.9 / 2 / 7 / 13 | 44 / 61 / 78 % |
| PO arrival, supplier date as written | 109 | 4 / 40 | 32.1 % | 0 | 4.8 / 2 / 7 / 13 | 49 / 61 / 82 % |
| arrival, date_kind arrival | 73 | 3 / 24 | 39.7 % | 0 | 3.9 / 1 / 7 / 13 | 58 / 66 / 84 % |
| arrival, date_kind ship (+3 d) | 36 | 1 / 16 | 2.8 % | −2.5 | 6.9 / 3.5 / 9 / 15 | 17 / 50 / 67 % |
| production, all linked orders | 7,526 | 9 / 1,782 | 36.1 % | 0 | 4.3 / 1 / 5 / 13 | 54 / 69 / 83 % |
| production, orders hit | 168 | 0 / 211 | 3.6 % | −3 | 6.0 / 3 / 7 / 14 | 7 / 57 / 76 % |
| production hit, planned completion | 213 | 3 / 163 | 55.4 % | 0 | 4.0 / 0 / 4 / 15 | 64 / 74 / 81 % |
| customer, margin date, all lines | 10,023 | 1,191 / 3,908 | 5.3 % | +6 | 12.7 / 7 / 15 / 32 | 16 / 31 / 54 % |
| customer, margin date, flagged late | 120 | 12 / 191 | 9.2 % | +2 | 12.3 / 6 / 17 / 35 | 22 / 37 / 56 % |
| customer, UI expected, all lines | 6,985 | 176 / 1,761 | 4.8 % | +6 | 10.8 / 6 / 13 / 27 | 15 / 32 / 58 % |
| customer, due (baseline), all lines | 10,041 | 1,181 / 3,900 | 4.9 % | +8 | 16.1 / 8 / 21 / 39 | 17 / 29 / 46 % |

- Read: the engine's ship-date offset (+3 calendar days) makes arrivals worse than the supplier's date as written (actual earlier in 2/3 of ship-date events). On orders the engine pushes, the plan date is right more often than our pushed date (55 % vs 4 %): most hit orders finished on plan. Customer lines ship a median 6 days after any date we compute (no T2 in this package); our margin date beats the bare due date on mean error, not on exact matches.
- Not done: the T2 table in this package (the margin date is the plain slack); per-supplier ship days.

## Confirmations: why so many mismatches (29 Nov 2026, branch `fix/confirmation-mismatches`, from `dev`)
- The 5 `check-v2` mismatch documents of the 27 Nov store (conf-v5 readings): 1 real difference (a smaller confirmed quantity), 2 reading errors (a position number read as the quantity; a quantity counted in thousands not converted), 4 check-rule mismatches (two ship dates on/before the requested date made "late" by the assumed 3 ship days; one order re-dated by Innova before the supplier confirmed; one descriptive "D" line turned into a wrong item + missing line). Decisions: `decisions.md`, 29 Nov.
- `check-v3` on a copy of the store: mismatch 5 → 3 (all quantity: 1 real, 2 reading errors), checked "to check" 1 → 3, matched 1, not compared unchanged (8 to check, 29 not a confirmation). No LLM call.
- conf-v6 grounding replayed on the stored readings (no LLM): 6 of 579 returned values not in the PDF text; it changes none of the 5 mismatches (both misread values are written in the PDF).
- Tests: `test_confirmation_check.py` (+13 table rows), `test_confirmation_bridge.py` (+4, 2 updated to the new rules).

## Stock rules: ablation, past-due netting, usable warehouses (29 Nov 2026, branch `fix/stock-rules`, from `dev` `ecd413f`)
Live package `app_live_2026-11-27_stock2024`, app defaults (stock on), announced mode, no LLM; whole-package engine scored like the daily replay (same confusion table: 40/1/224/12 reproduced). Aggregates only; scripts and per-variant outputs in an owner-only folder outside git. Decisions and the questions for Innova: `decisions.md`, 29 Nov 2026.
- **Ablation, recall 2025 / H2 (precision ~0.94-0.99 everywhere, FP = 1):** defaults 0.152 / 0.134; stock off (reference only) 0.345 / 0.319; backfill off, STOCK_ITEM=event, max age 1 / 7 / calendar: unchanged; overlap unknown 0.170 / 0.143; overdue demand off 0.136 / 0.118, limit 60 0.155 / 0.134, no limit 0.148 / 0.134; overdue supply limit 30 0.163 / 0.134, no limit 0.148 / 0.126. No rule explains the drop; the stock reading does. Base rate of the event truth 95 % (13 negatives in 2025): precision cannot show the value of stock; line-level precision does not move with stock either.
- **Fix:** with `PAST_DUE_DEMAND=separate` the demands needed in the 7 days before the email day were out of the allocation and out of the stock netting; they now take the stock first (`s05.stock.overdue_until`).
- **New setting `STOCK_WAREHOUSES`** (default empty = all of the table); the production-issue list is recommended on the data machine (0 events change on this package).

| | 2025 before | 2025 after | H2 before | H2 after |
|---|---|---|---|---|
| TP / FP / FN / TN | 40 / 1 / 224 / 12 | 46 / 1 / 218 / 12 | 16 / 1 / 103 / 4 | 19 / 1 / 100 / 4 |
| precision (95 % CI) | 0.976 (0.87-1.00) | 0.979 (0.89-1.00) | 0.941 (0.73-0.99) | 0.950 (0.76-0.99) |
| recall (95 % CI) | 0.152 (0.11-0.20) | 0.174 (0.13-0.22) | 0.134 (0.08-0.21) | 0.160 (0.10-0.24) |
| announced alert precision, all (n) | 0.830 (318) | 0.830 (318) | 0.778 (153) | 0.778 (153) |
| announced alert precision, High (n) | 0.952 (42) | 0.958 (48) | 0.889 (18) | 0.905 (21) |
| line level: precision / recall | 0.401 / 0.016 | 0.432 / 0.021 | 0.427 / 0.022 | 0.436 / 0.026 |
| events cleared by stock (stock > 0, no customer late) | 193 | 167 | 94 | 83 |
| stock off, for reference: TP / recall | 91 / 0.345 | 91 / 0.345 | 38 / 0.319 | 38 / 0.319 |

- Read: the fix recovers 6 of the 51 events stock cleared (2025) at no FP; the rest is the reading itself. On the 46 still cleared with late customers, the reconstructed balance stayed > 0 until the delayed line arrived on 43; whether that stock was free (reservations, blocked or quality stock) is a question for Innova, not something the export can show.
- Tests: `test_stock_overdue.py` (past-due netting table, no double count across the three modes), `test_stock_reader.py` (usable warehouses table, parser), `test_stock_settings.py` (setting, simulation identity only when set).

## Need dates, the supplier's other lines, uncertainty flags, "no impact found" (29–30 Nov 2026, branch `fix/engine-need-dates`, from `feat/backtest-date-error`)
Live package `app_live_2026-11-27_stock2024`, announced mode, no LLM. Aggregates only; the case and the scratch scripts are in an owner-only folder outside git. Details and the root cause: `docs/reference/decisions.md` (29 Nov 2026, two entries).
- Root cause of the owner's case: the two production orders that waited were **several-line orders** (the reference dates the header's components by its latest line, two months late), and **another open line of the same item from the same supplier**, due on the email day, was counted as arriving on time (it came with the late line). A third order was created after the email (legitimately unknown).
- New: `NEED_DATE_LINES` (app default `earliest`), `SIBLING_SUPPLY` (app default `with_delay`), `NEED_DATE_MOVES` (built, default `off`); link columns `need_date_earliest`, `need_date_latest`, `plan_lines`, `mrp_need_date`; `impact_events.uncertainty` with 5 flags (`steps/s09_proposal/uncertainty.py`), carried by the API (`EventCard.uncertainty`) and shown in the UI as an "uncertain: <reason>" badge. Innova's "never accept delays": `accept` is shown "No impact found — keep monitoring" (with a flag: "— check") and now gets a draft asking for the date in writing and the original date kept (announced, high link). Tests: `tests/test_need_dates_uncertainty.py` (33 cases), `system/ui/src/api/uncertainty.test.tsx`; eval cases and the trace page regenerated.

| 2025 (318 events) | before (app defaults of `dev`) | after |
|---|---|---|
| event level customers late TP / FP / FN / TN | 40 / 1 / 224 / 12 | 88 / 3 / 168 / 15 |
| precision / recall | 0.976 / 0.152 | 0.967 / 0.344 |
| H2: TP / FP / FN / TN, precision / recall | 16 / 1 / 103 / 4, 0.941 / 0.134 | 38 / 2 / 77 / 7, 0.950 / 0.330 |
| events where production waited for the PO: precision / recall | 0.667 / 0.224 | 0.673 / 0.476 |
| replay announced alerts precision (2025 / H2) | 83.0 % / 77.8 % | 80.4 % / 75.2 % |
| replay High alerts: n, precision (2025 / H2) | 39, 94.9 % / 18, 88.9 % | 87, 95.4 % / 41, 92.7 % |
| truly-late lines caught by announced only (2025 / H2) | 5.7 % / 4.8 % | 6.3 % / 5.2 % |
| PO arrival exact (H2) | 27.5 % | 27.5 % (unchanged) |
| production orders flagged hit (2025): n, our completion exact / plan date exact | 420, 7.1 % / 44.1 % | 1,573, 5.0 % / 41.8 % |

- Flags with the new defaults: 213 of 318 events have at least one (link_uncertain 121, mrp_moved 69, stock_decisive 63, supply_uncertain 55, need_date_uncertain 20). "No impact found" events: 217, of which 126 flagged; production waited on 40 % of the flagged and 27 % of the unflagged. Production-waited precision / recall flagged 0.69 / 0.55, unflagged 0.57 / 0.24.
- The case now: `chase` (Medium), 1 production order hit by 15 days, customers hold, flags `need_date_uncertain, supply_uncertain` (before: accept, Low).
- Not done: `make test` (needs the main checkout's .env and Docker); the alerts precision fell 2–3 points because the earliest-line need dates change the link sets; on hit orders our pushed completion is worse than the plan date (to look at with Innova).

## No extra shipping days: `SHIP_DAYS` (30 Nov 2026, branch `fix/no-ship-days`, from `dev` `290e721`)
Owner's instruction: a supplier's ship date is taken as given. New setting `SHIP_DAYS` (app default 0; engine reference 3; `SHIP_DAYS_BY_SUPPLIER` still overrides per supplier), used by the impact engine (every app path) and the confirmation check (`check-v4`: a ship date on or before the PO date is on time). Details and the evidence table: `docs/reference/decisions.md` (30 Nov 2026).
- Live package, ship-date events: PO arrival exact 2.8 % → 19.4 % (H2 2025), 5.8 % → 20.2 % (2025); all events 27.5 % → 33.0 % (H2).
- Event level customers late: precision 0.951 → 0.943, recall 0.339 → 0.287 (H2); 0.969 → 0.963, 0.371 → 0.309 (2025). The +3 acted as a pessimism margin.
- Eval cases regenerated (stock on and off).

## The confirmation flow (30 Nov 2026, branch `feat/confirmation-flow`, from `dev` `023cb67`)
Owner's flow: a matched confirmation is recorded as the PO line's confirmed promise without a planner ("Confirmed (automatic)", with Undo; `CONFIRMATIONS_AUTO_RECORD`, default on); a difference gets "Record supplier's values" next to the suggested reply; a document to check can be recorded with a reason or marked "not a confirmation / ignore". Every action is a new row in our append-only `confirmed_promise` table (migration 0008) and one audit row; nothing is sent and nothing goes to the ERP. A recorded date later than the PO line's original promise becomes a delay case on Supplier follow-up from the email day ("From confirmation"), with the full impact. Details: `docs/reference/decisions.md` (30 Nov 2026).
- API: `GET /ui/confirmations` adds `status`, `recorded`, `values`, `can_record`, `status_counts`, `auto_record`; `POST /ui/confirmations/{id}/record|undo|ignore`; `EventCard` / `DayItem` add `promise` (and the card `from_confirmation`). The web proxy routes and zod schemas follow; the UI shows the status chips, the counts, the buttons and the badge.
- CLI: `innova-agent confirmations auto-record [--as-of]`.
- Tests: `tests/test_confirmed_promise.py` (state machine and value read-back, table-driven), `tests/test_api_confirmation_flow.py` (Postgres: auto-record, undo, record, reason, ignore, roles, the delay case on the email day and not before), `tests/test_app_role.py` (append-only), Vitest (UI page, badge, adapter; web routes), one Playwright step (record and undo on a difference, the automatic chip).
- Not done: `make test` and the Playwright run (they need the main checkout's .env and Docker).

## Windows server kit (30 Nov 2026, branch `feat/windows-deploy`, from `dev` `5abbb0c`)
Innova hosts the app on their Windows Server "inn-analytics", natively, IIS as the HTTPS front door. Details: `docs/reference/decisions.md` (30 Nov 2026); owner's steps: `deploy/windows/RUNBOOK.md`.
- Code: `current` as a symlink or (Windows) the pointer file `current.txt` (`CURRENT_LINK`, read the same way everywhere, `DATA_DIR` included); the run lock on Windows (`msvcrt`); retried replace of files a reader holds; prune that skips a package still open; `MACHINE=server` = silver; `tzdata` declared for Windows.
- Kit `deploy/windows/`: `install.ps1` (prerequisites, folders + ACLs, service account, secrets, Postgres roles, uv sync, migrations, web build, WinSW services, tasks, IIS, health), `update.ps1`, `uninstall.ps1`, `jobs/run-job.ps1`, `services/*.xml`, `iis/web.config`, `env.template`, `web.env.template`, `RUNBOOK.md`.
- Tests: `tests/test_current_link.py` (both forms, migration between them, refusals, the runner, Windows lock and replace simulated, Windows paths), one nightly in pointer mode in `tests/test_nightly_runner.py`.
- Not done: running the kit on a Windows machine, a PowerShell parse check (no `pwsh` here), `make test` (needs the main checkout's .env and Docker).

## Ship days back to 3 for the impact (2 Dec 2026, branch `feat/impact-ship-days`, from `dev` `bf225ce`)

- `SHIP_DAYS` default 3 (impact engine); new `CONFIRMATION_SHIP_DAYS` default 0 (confirmation check, dates as written). Compose and the Windows env template carry both.
- Why: the 2025 backtest (decisions.md, 2 Dec) — at 0 the engine missed 16 real late-customer delays and avoided no false alarm.
- Eval cases regenerated (the ship_date case hits again).

## ERP export from the raw views (2 Dec 2026, branch `feat/erp-raw-build`, from `dev` `bf225ce`)
- `steps/s01_email_in/raw_build.py`: the data machine's build SQL on the raw NTS / Cyberplan views; `export.open_stream` (chunked fetch); `export_job`: map `raw:` section, `build: raw`, scratch DuckDB, manifest `stock` and `notes` blocks, result `warnings`; settings `ERP_PRODUCTION_ACCOUNT`, `ERP_COMPANY`, `ERP_STOCK_ANCHOR` (Windows env template too). Map filled with the confirmed views (`innova.*` in `UNITN`).
- Parity (`scripts/check_raw_build_parity.py`, data machine's raw files, counts only): 12 of 12 ERP tables reproduced row for row (one column with float noise < 1e-9); stock anchor found on its own.
- Tests: `tests/test_raw_build.py` (loading as text, every derivation hand-worked, stock roll-forward, anchor candidates, refusals, companies, package check), `test_connections_erp.py` (repo map, unmapped raw table, end to end on Postgres), `test_connections_api.py` (unmapped via a test map).
- Not done: a run on Innova's SQL Server; stock backfill on the server's packages.

## IMAP mail source (2 Dec 2026, branch `feat/imap-source`, from `dev` `fd12099`)
- `ImapSource` built (`steps/s01_email_in/sources.py`): app-password login, read-only (EXAMINE, BODY.PEEK[], only UID SEARCH / FETCH), UID continuation with UIDVALIDITY in `imap_state.json`, per-poll cap, one reconnect, reason codes.
- Settings `LISTENER_SOURCE`, `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_FOLDER`; `listen` without `--source` uses `LISTENER_SOURCE`; the Windows listener service passes none; `update.ps1` refreshes the service XMLs.
- Tests: `tests/test_imap_source.py` (fake server: read-only commands, day then UID, restart, backfill, UIDVALIDITY, empty folder, cap, quoting, auth failure without password or address, reconnect, CLI refusals and a CLI run, the listener on IMAP).
- Not done: a run on the real mailbox.

## Sign in with Google (2 Dec 2026, branch `feat/google-signin`, from `dev` `6996b6d`)
- Agent: `POST /auth/verify-google-user` (active account by email, audit `user.login` method google; refusal `user.login_failed`); `users.get_active_user_by_email`.
- Web: Google provider when `AUTH_GOOGLE_ID`/`AUTH_GOOGLE_SECRET` are set (`src/auth.ts`); rules in `src/lib/google-signin.ts` and `src/lib/auth-callbacks.ts`; login page button (`src/app/login/google-button.tsx`) and generic refusal message (EN/IT); `/login` CSP allows Google in `form-action`.
- Config: the downloaded client JSON at `AUTH_GOOGLE_CLIENT_FILE` (`config\google.json`; `install.ps1`/`update.ps1` add the web.env line and set its ACL, `Set-GoogleClientFile`), or id/secret env; `deploy/windows/web.env.template`, compose web env; setup in `docs/reference/connections.md` §4.
- Not done: a real Google sign-in (needs the OAuth client); e2e covers the page without Google configured.


## The app opens without a data package (2 Dec 2026, branch `fix/me-without-data`)
- Fresh install (first deploy on Innova's server): `/api/ui/me` returns `data_available: false` with null days on the agent's 503; the SPA keeps the menu, sends an admin to Settings → Connections and shows a "no data yet" state on the data screens (EN/IT). `/ui/admin/assignments` lists users without a package; Connections no longer waits for the users list.
- Tests: web `ui-api.test.ts` (no package, other failures), UI `App.test.tsx` (admin lands on Settings, data screen empty state, role without Settings), agent `test_scoping.py` (assignments without a package).
