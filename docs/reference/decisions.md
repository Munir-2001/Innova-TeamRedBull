# Decisions

## 2026-10-26 — Agent harness inside the product
- The in-product "agent" is a thin, deterministic harness: tools = `get_line`, `get_thread`, `get_supplier_history`, `render_template`, `llm_rephrase`, `llm_extract`. Loop and decisions are in code; the LLM is limited to extraction and wording. This keeps it auditable and runnable on a laptop.

## 2026-10-26 — Evaluation harness
- Separate folder `evals/` with fixed eval sets built from history: extraction vs dates planners typed in the ERP, link accuracy, trigger backtest, draft checks (facts unchanged, language, tone rubric). Every prompt/model change runs `make eval` and is compared with the previous run.

## 2026-10-26 — google-research/harness2 not adopted
- Research framework that recursively edits an agent's harness (prompts, tools, memory, control loop) against benchmarks, using OpenCode/Codex executors and cloud models (Vertex/Claude). First commit Oct 2026, no releases, "not officially supported", no built-in sandbox.
- Not suitable as the runtime, and real Innova data must not go through it.
- Possible later use: offline optimisation of our extraction/drafting prompts on a synthetic or sanitised eval set, inside an isolated environment, only with Innova's consent.

## 2026-10-26 — Phase 0 choices

**Synthetic fixture schema is provisional.** `docs/data-dictionary.md` was not available when Phase 0 was built, so the generator (`services/agent/src/innova_agent/fixtures/`) guesses column names (e.g. PO key = `po_year/po_series/po_number/po_line` for `a/s/n/line`, `need_date`, `erp_confirmed_date`, `erp_confirmation_entered_on`). It writes the same file layout as the real `DATA_DIR` (`innova_analytics.duckdb`, `emails/email_llm_notes.duckdb`, `model/predictions_*.parquet`) plus a `suppliers` table and `MANIFEST.json`. **First task of Phase 1: reconcile the generator with the data dictionary** so import code is identical for real and synthetic data.

**Synthetic ground truth is a separate file.** Email kinds, line lateness and the full promise history (`promised_date` + `known_on`) live in `truth/ground_truth.duckdb`, which the importer must never read. Only tests and evals use it (e.g. Phase 1's reference query, Phase 2's backtest).

**ERP export is an end-of-period snapshot.** `erp_confirmed_date` is the last promise a planner had typed by the export date (one working day after the email announcing it), with `erp_confirmation_entered_on` as the day it was typed. as_of replay must not read a value entered after as_of; earlier promises come from emails/LLM notes. Generator tests enforce that nothing in the importable tables (ERP promises, status emails, predictions) is dated before it was knowable.

**Real-data guard.** `seed-synthetic` refuses to write into a folder that has `innova_analytics.duckdb` without a `MANIFEST.json` saying `"synthetic": true`, so it cannot overwrite a real `DATA_DIR`.

**Auth.** Auth.js v5 credentials provider in the web app; credentials are checked by the agent (`POST /auth/verify`, argon2id), protected by a shared `INTERNAL_API_TOKEN`. The agent owns the users table, so there is one DB owner. Sessions are JWT cookies (8 h), but every page re-reads the user's role and active flag from the agent (`GET /auth/users/{id}`), so deactivation/demotion apply on the next request; a deactivated user is signed out via `/session-ended`. Role rules live in `apps/web/src/lib/roles.ts` and are **deny by default**: a route missing from `ROUTE_ROLES` is forbidden, and a unit test fails if any app page does not call `requireAccess("<its route>")`. The proxy is the first line only; unauthenticated `/api/*` gets 401 JSON. Login throttle (agent memory, one process): atomic check-and-reserve, 5 attempts per email and 100 overall per 15 min (stops spraying), bounded key table; failures and throttles are audited by user id, never by email. Known trade-off: 5 bad attempts lock that email for 15 min (lockout DoS by a colleague); per-client-IP keys need the web app to forward the client IP — revisit if it becomes a problem.

**Audit log immutability.** A Postgres trigger rejects UPDATE/DELETE/TRUNCATE on `audit_log`. The app currently connects as the table owner, who could drop the trigger; before go-live, run the app with a role that has only INSERT/SELECT on `audit_log` (Phase 3 hardening).

**Next.js 16 Cache Components off.** Every screen is per-user and per-`as_of`, so pages render at request time. Revisit if a screen benefits from caching.

**No Google Fonts.** `next/font/google` fetches fonts at build time; replaced with a system font stack to keep the build offline/on-prem.

**Job queue.** `jobs` table, single worker, `FOR UPDATE SKIP LOCKED`. Claim (→ `running`) commits in its own transaction, the handler runs with no open transaction, the outcome is recorded in a third — so the UI can show `running` and long imports hold no locks. On start the worker re-queues jobs left `running` by a crash, so **handlers must be idempotent**. Failures are recorded on the job row (status, error, duration). Phase 0 registers only `noop`.

**Containers.** App containers run as non-root with read-only root FS, all capabilities dropped, `no-new-privileges`, PID limit; ports bound to 127.0.0.1. `.env` is created with mode 600. Before a shared-server install: drop the agent port mapping and disable `/docs`, set `AUTH_URL` instead of `AUTH_TRUST_HOST` if exposed on the LAN.

**`.gitignore` is the data firewall.** Besides `.duckdb/.parquet/.mbox/.eml/.csv` it blocks spreadsheet, mail-store, SQLite/dump, archive and pickle formats and any `var/` folder. Only `services/agent/tests/fixtures/**/*.csv` may carry CSVs.

**Dates.** Working days = Italian public holidays (`holidays` package) + weekends + optional closure dates (`innova_agent/workdays.py`). Per-supplier closures will be passed in from Phase 2.

## 2026-10-26 — Phase 0.5 backend (synthetic data in the real schema + UI read API)

**Synthetic data now uses the real dictionary.** `fixtures/scenario.py` simulates (every fact carries the day it became known); `fixtures/export.py` writes the exact tables/columns/types of `docs/data-dictionary.md`: `innova_analytics.duckdb` (`po_lines`, `production_orders`, `production_components`, `prod_customer_chain`), `emails/*.parquet` (emails with `TIMESTAMPTZ` Europe/Rome, annotations, PO-level links with `items`, LLM notes with the dictionary enums), `model/predictions_test.parquet` (only lines ordered Apr–Dec 2025). Orders span 2024-10 → 2025-12 so the acceptance dates have 44 / 60 / 75 open lines (31 Mar / 30 Jun / 30 Sep 2025). Accounts are 8-digit with groups 1901/1902/1906; 19010412 and 19020412 share the last 4 digits on purpose; 19013047 is an agent that sends most 1902 suppliers' mail. A test pins every column list to the dictionary.

**Optional reference files.** `reference/suppliers.parquet` (supplier, name) and `reference/items.parquet` (item, description) are NOT in the real export. The API uses them if present, else `name`/`description` are null and the UI shows the account/item code. Innova may supply them later.

**Need date.** v1 `need_date = d_original` (dictionary §2), exposed as `need_date_source: "d_original"` in `/ui/meta`. Confirm with Innova (open question 1).

**Supplier promise as of a date.** Email LLM notes only (dictionary §4 rule: promise events, `affects_delivery ≠ 'no'`, `sent_at ≤ as_of`), dropping dates outside order −60 d … +730 d (the ~2.5% implausible years). The ERP `d_due` is end-state, so it is used only when `as_of ≥ data_end` (MANIFEST `export_date`, else the max date in `po_lines`).

**Open lines** follow the dictionary: `d_order ≤ as_of AND (d_received > as_of OR (d_received IS NULL AND closed_flag='C'))`. Lines closed without receipt show as `cancelled` but are never "open" (close date unknown).

**State rules** (`readmodel/domain.py`, table-tested): received → cancelled → shipped (shipping/arrival notice or first receipt) → overdue (as_of past promise, or need date if none) → ordered / awaiting_confirmation (no promise; < / ≥ 3 wd since order) → confirmed_late (promise after need) → at_risk (promise slipped later, or model score ≥ 70) → confirmed_on_time.

**Thread state** per line: an unanswered supplier question/proposal (`question_or_info`, `partial_delivery`, `anticipation`) → waiting on Innova; otherwise an Innova email with no supplier email after it → waiting on supplier. Innova `reply` and `cancellation` mails don't put us waiting on the supplier.

**Language of a draft** = supplier group (1901 → Italian, others → English). The real emails have no language column; revisit with an LLM language tag later.

**Risk score.** `p_late_order_time × 100`, joined on `order_code + item` (`order_code` is per PO in `po_lines`; a PO never repeats an item in the synthetic data — verify on real data). `p_late_with_emails` is never used (not replay-safe). No score before Apr 2025 → `null`.

**Downstream (approximation).** The export has no PO-line → production link; a PO line feeds production components with the same item, `d_needed` between its order date and need date + 21 days, not yet issued at as_of. Revisit when Innova confirms how allocations work.

**Follow-up preview.** `/followups?status=to_approve` runs simple pure trigger rules with one candidate per line and max 3 per supplier, and skips the do-not-chase list (default `19013047`, env `DO_NOT_CHASE`). The tested engine with persisted guards is Phase 2; approvals persist from Phase 3. The "Sent" tab is Innova's real outbound mails of the last 20 wd. Templates use only data facts (tested).

**Caching / performance.** One in-memory DuckDB per data version (cache key = file mtimes); per-as_of line views cached (LRU 64). `/lines` ≈ 5 ms warm on synthetic. `/today` computes 8 weekly KPI snapshots. For the real 92k lines / 4.3M components, supplier stats build views for all lines ordered by as_of in Python, which may be slow; move to SQL or precompute in Phase 1 if needed.

**Contract deviation.** `GET /suppliers/{account}` returns the open lines as `open_line_items` (the parent's fix; `open_lines` stays the count).

## 2026-10-26 — Phase 0.5 frontend

**Screens depend only on the API contract** (`docs/ui-api-contract.md`, mirrored by zod schemas in `apps/web/src/lib/api/schemas.ts`). Real data in Phase 1 changes the agent, not the screens.

**as_of lives in the URL** (`?as_of=YYYY-MM-DD`, omitted when it is today) so replay views are shareable. Pages read it from a header the proxy copies from the URL (`getAsOf()`); the shell reads it client-side from `useSearchParams` because **layouts do not re-render on search-param navigation**. Sidebar badges refetch via `/api/counts` when the date changes.

**Detail sheet is client-side.** `?line=` is set with `history.replaceState` (no server round trip) and the sheet fetches one line from `/api/lines/[key]`, so opening a line never re-runs the 20k-line list query.

**TanStack Table v9** (current stable) with explicit features (sorting, visibility, sizing) in `components/table/table-features.ts`. The table is an ARIA `grid` with `aria-rowcount`/`aria-rowindex` and `aria-activedescendant` so j/k movement is announced despite virtualisation; first cells are links for browse mode.

**Keyboard**: global `g t / g r / g f / g i / g s`, `/` and ⌘K; follow-ups `j/k/a/r/e`. Single-key shortcuts never fire while typing, on key repeat, or while any dialog/menu/listbox is open; follow-up keys act only when focus is on the page or inside the board.

**Tokens** in `globals.css` (cool grey ramp, one blue accent, muted state colours, 12/13/14/16/20/28 type scale, IBM Plex via local @fontsource files — no network at build). All text/state pairs measured ≥ 4.5:1 in both themes. The `dark:` variant is `&:is(.dark *):not(.light *)` so `/dev/ui` can show light and dark side by side; next-themes uses the class `theme-light` on `<html>` for light.

**Approvals, snooze, do-not-chase, thresholds are UI previews** (optimistic + undo, labelled "Preview"); persistence and the audit trail arrive in Phase 3, the tested trigger engine in Phase 2. Planner filter is omitted: the ERP export has no planner field.

**`.gitignore` patterns are root-anchored** (`/data/`): an unanchored `data/` also matched `apps/web/src/components/data/`, which hid those files from git *and* from Tailwind's source scanning (classes used only there were never generated).

## Visual redesign — "Bolla · DDT carbon set" (27 Oct 2026)

- **Process.** Used the impeccable skill (installed project-local in `.claude/skills/impeccable`; telemetry disabled with `IMPECCABLE_NO_TELEMETRY=1`). Product truth is in `PRODUCT.md` and the direction contract in `.impeccable/surfaces/apps-web.md`. The direction was chosen by the user from four sketches.
- **What still binds from `docs/ui-design-brief.md`.** The working rules: tables first, colour only for state, keyboard-first, relative and absolute dates in wd, skeletons, right-hand sheet, AA in both themes, and the brief's sparklines, 3px row stripes and theme toggle at the foot of the rail. **What no longer binds:** IBM Plex, the blue accent and the "quiet control room" look.
- **World.** Italian delivery-note / carbonless order-form set:
  - a white sheet with one violet "form ink" (`--primary #3e3496`) drawing every 1px rule and field label
  - a canary-copy nav rail (`--sidebar #f3e07a`) and canary selection
  - the pink copy for replay (`--replay #f9dbe4`)
  - the dark theme is a violet-black "carbon sheet"
  - square corners (radius 2px) and no shadows except popovers
- **Type.** Archivo (variable width) for the UI and Martian Mono (at 75% width) for codes and figures. Both are self-hosted through `@fontsource-variable` and `next/font/local`, with no CDN.
- **Signature: carbon promises.**
  - A superseded promise date shows as a faint violet impression above and right of the current date. It is `aria-hidden`, with sr-only "was X".
  - The sheet adds a `CarbonStack` (white / yellow / pink copies, newest on top) next to the promise chart.
- **Contrast is tested.** `tests/unit/tokens-contrast.test.ts` parses `globals.css` and asserts ≥4.5:1 for every text and ground pair in both themes.
- **Narrow screens.** The rail becomes icons-only below `md`; Today's line lists use container queries. Phones remain secondary (the brief sets usability at 1024px).
- **Review outcome.** The finish review needed two rounds: 5/8 fixes resolved, the sparklines kept by citing the brief, and 2 partial items on how literally the carbon overlaps. The user decides on those.

## UI direction changed to standard shadcn/ui (27 Oct 2026, same day)
- **Why:** the user rejected the "Bolla · DDT carbon set" look ("i dont like the ui at all please have a premium looking nice shadcn ui"). They chose the Vercel/shadcn reference with a neutral (black/white) accent.
- **Now:**
  - shadcn neutral theme (hex tokens, AA unit-tested), Geist Sans/Mono via the `geist` package (offline)
  - rounded-xl cards with shadow-xs, a shadcn-style sidebar and top bar, metric cards with trend badges, and segmented filters
  - an amber replay band
- **Removed:**
  - the Bolla-only tokens (`rule`, `carbon`, `copy-*`, `sidebar-muted`)
  - the Archivo and Martian Mono fonts
  - `.impeccable/design.json`
- **Kept:**
  - every behaviour, screen and test
  - the brief's sparklines, row stripes and toggle placement
  - the promise-history stack, restyled as stacked cards
- Documented in `DESIGN.md`.
- Screenshots in `docs/archive/screenshots/shadcn/`. The Bolla screenshots are kept in `docs/archive/screenshots/redesign-bolla/` for reference.
- Motion pass (27 Oct 2026): hover, press, entry and stagger animations added, all disabled under reduced motion. See DESIGN.md → Motion.

## `order_code` is display-only; model scores join on (a, s, n, r) (27 Oct 2026)
- **Problem:** `order_code` (e.g. `O2025xxxxxxxx /1`, value removed 11 Nov 2026) leaves out the order series `s`. In the real export, 1,443 codes are shared by two PO lines (series `''` and `C`). Joining `model/predictions_test.parquet` on `order_code` gave 31,677 matches for 31,140 scores, so 537 scores could attach to the wrong line.
- **Decision:**
  - `order_code` is for display and search only, never a join key.
  - The prediction export now carries the full PO-line key `(a, s, n, r)`, unique per row and with unchanged scores, and the read model joins on it (`readmodel/store.py`).
  - The earlier `order_code + item` join is removed, and no `order_code + supplier + item` workaround is used.
- **Old files are rejected:** a predictions file without `a, s, n, r` raises `DataUnavailableError` with a clear message, rather than silently showing "no score".
- **Synthetic data:** the synthetic generator writes the same key.
- **Applied 27 Oct:** the new `predictions_test.parquet` (31,140 rows, unique `(a, s, n, r)`, scores identical to the old file, every key matching a PO line) and the updated dictionary are in `~/Downloads/Innova_Work` and `docs/`.
- **Only the named file is read:** the read model opens exactly `model/predictions_test.parquet`. Older copies such as `predictions_test_v1_ordercode_only.parquet` are ignored even if they are in the folder.

## Phase 1 decisions (overnight run, 27 Oct 2026)
- **Read path stays on DuckDB, read-only, as of a date.** Screens read the analytics store in `DATA_DIR` directly (attached `READ_ONLY`, Parquet read in place), as CLAUDE.md's stack describes.
  - `make import` loads into Postgres only what the operational side refers to: `po_line_ref` (key a-s-n-r), `supplier_ref`, `model_score`, plus the `import_run` log. No email text or names are copied into Postgres.
  - *Why:* one source of truth for facts; nothing personal duplicated; lists answer in < 1 s.
- **Raw `emails.parquet`.** The real file is the raw mailbox parse (`i`, `date` text, `from_`, `to`). `importer/sources.py` maps it to `email_id`, `sent_at`, `sender`, `recipients` for every reader. `i` equals the clean `email_id` for all 35,827 emails; 2 dates are empty and become NULL.
- **Promise history:**
  - It follows dictionary §4 (event list, `affects_delivery ≠ 'no'`, `known_on` = email date).
  - "Plausible year" is implemented as the window [order − 60 d, order + 730 d].
  - The ERP original date is not added as a promise point. It is already shown as the need date (v1 `need_date = d_original`), and adding it would mark every line as confirmed.
- **Impact v1 (as built, generic):**
  - A PO line links to production orders whose components need the PO item between the order date and the ERP promise (`d_original`) + 30 d, not yet issued, and whose production order existed by as_of.
  - Customer lines link through the production-order header (a, s, n) when not shipped by as_of.
  - `source = 'as_built'`, `confidence = 'medium'`.
  - *Expected receipt* = `d_original` (conservative; the live promise needs per-date email logic).
  - **Bug fixed:** the old join compared production-order codes in two formats and never matched on the real data.
- **Impact coverage at 2025-06-30** (open, received-later lines): 57.1 % to production, 52.2 % to customers (plan ≈ 63 / 57). Reported, not tuned. The gap comes from the as_of filters (production order must exist; customer line not yet shipped).
- **"At risk" covers 87 % of open lines** (3,527 / 4,054 at 2025-06-30) under the documented rule. It matches the independent SQL exactly. Not tuned; flagged for review with the Phase 2 backtest.
- **Planner:** the `planner_assignment` table is empty by default and the filter is hidden while it is empty. Only supplier scopes filter lines; item-group scopes are stored but not applied (grouping to be confirmed). **Open question for Innova:** who plans which suppliers or items?
- **Performance:** working days use cached per-year prefix counts. Suppliers went from 6.6 s to 0.8 s on the real data.
- **`.env`:** `DATA_DIR` now points at `~/Downloads/Innova_Work`, mounted read-only. Tests and e2e still use the synthetic set.
- **`docs/` is git-ignored** (rule in `.gitignore` before this run). Decisions, progress and the overnight report therefore stay local and are not committed.

## Phase 2 decisions (overnight run)
- **Rules as config.** Thresholds and supplier closures live in `services/agent/config/rules.json`. `RULES_FILE` overrides the path. The do-not-chase list is the file list ∪ `DO_NOT_CHASE` in `.env` (seeded with 19013047). Unknown keys and invalid values are refused.
- **`no_reply` ladder.** Count Innova chasers since the supplier last wrote: 1 → reminder 1, 2 → reminder 2, ≥ 3 → escalate to planner.
- **`need_date_near`** no longer requires a known promise (spec: "within N wd, no shipping notice").
- **Guards, in order:**
  1. do-not-chase
  2. shipped or closed
  3. open follow-up on the line
  4. open follow-up on the thread (also within one run)
  5. supplier closure day
  6. weekly cap: ≤ `max_per_supplier_week` in any 5 working days, counting Innova's real chasers from the data and follow-ups pending or sent.

  Pending follow-ups count toward the cap; without that, a rerun handed a blocked line's slot to another line of the same supplier (found by the idempotency test).
- **Priority** = risk × impact × urgency (`engine/priority.py`):
  - risk = max(state weight, model score)
  - impact = 1 + 0.5 per customer line (≤ 4) + 0.25 per production order (≤ 4)
  - urgency = ×1 to ×2 as the earliest affected customer due date comes within 10 wd
- **Persistence.** `follow_up` table. A partial unique index enforces one open follow-up per line. `make replay AS_OF=…` is idempotent.
- **Backtest, Apr–Dec 2025** (`docs/archive/backtest-2025.md`):
  - 18,027 follow-ups in 189 wd (95 per day)
  - recall 21.2 % of later-late lines
  - median first follow-up 1 wd *after* the need date
  - noise 59.1 %
  - Driven mostly by `overdue_no_news`, and limited by the per-supplier weekly cap (the worst suppliers have hundreds of late lines). **Not tuned**; to review with the planners: per-supplier cap vs per-line chasing, and earlier triggers.

## Phase 3 decisions (overnight run)
- **Drafts.** Template (IT/EN) filled from facts, then `provider.rephrase`. The reworded text is kept only if every number-bearing token of the template is unchanged and none is added (`drafting.check_rephrase`); otherwise the template is stored and the reason goes to the audit log.
- **Provider.** `LLM_PROVIDER=fake` by default (no LLM calls). The real Ollama path (`OllamaProvider.rephrase`, one `/api/generate` call) is tested without network only. **To run in the morning** with the GPU free.
- **Send = approve.** Approval is the human decision. It marks the follow-up sent and exports an `.eml` to `OUTBOX_DIR` (`services/agent/var/outbox`, git-ignored, mounted into the read-only container). No SMTP, Gmail or Graph code exists.
- **Undo** returns a follow-up to the queue and deletes its `.eml`. Each action is audited (`followup.edit|approve|sent|reject|undo`).
- **Who decides.** Planners and admins approve, reject and edit; controllers read only. The web server action checks the role, and the agent trusts the internal token.
- **The UI shows the queue.** Follow-ups and Today use the persisted queue once the engine has run; before that, the read-only preview (whose ids are not actionable).
- **Security.** The API and worker connect as `innova_app`, which has SELECT and INSERT only on `audit_log`; UPDATE, DELETE, TRUNCATE, ALTER and DROP TRIGGER fail (tested). Migrations run as the owner. `APP_DB_PASSWORD` was added to `.env`, and `make env` generates it.

## Impact chain — data contract (28 Oct 2026)
- **One interchange format.** The data machine exports Parquet files to `$DATA_DIR/contract/` with a MANIFEST (`contract_version`). The importer validates the whole package (columns, types, keys, enums, counts) before writing anything. The synthetic generator writes the same package.
- **Two tables added** beyond the brief:
  - `production_customer_links`: production order → customer line. The brief lists the chain but no table for this hop.
  - optional `reference/` files for names.
- **Replay safety in the data.** Each link table carries `known_on`, and customer confirmations carry `d_confirmed_known_on` (null = known from the order date). Risk scores are keyed by scoring date.
- **Stock-unknown mode** applies when `stock_projection` is absent, or an item has no snapshot ≤ as_of. Every later user of the item counts as affected and is flagged.
- **Need date** comes from a setting `need_date_field`, default `d_original`; `d_need_mrp` is reserved for Innova's real MRP field.
- **No prices** in the contract.

## Plan v1 and handoff of 29 Oct adopted (29 Oct 2026)
- **CLAUDE.md rewritten** around the one question and the chain. The plan and handoff are copied to `docs/archive/impact-engine-plan.md` and `docs/archive/handoff-2026-10-29.md`; the handoff wins where they differ.
- **Two machines.** The silver Mac holds the real data. This laptop builds the app on synthetic data only.
- **Rules now in CLAUDE.md:**
  - "our estimate" labelling on history, never mixed with the MRP proposal
  - lead time p80 per supplier × item (`ar_ggrior` is unusable)
  - impact sources `as_built` / `bom` / `mrp`; phantom BOMs; item → BOM direction; `upper(trim())` on codes
  - stock-unknown worst case
  - low-confidence link → no draft without a planner check
  - production capacity out of scope
- **Role rename and per-planner scoping are on hold** until the chain works.
- **Parked screens:** Inbox, supplier scorecard pages, user management, Gmail.
- **`docs/data-contract.md` (draft 28 Oct) is now provisional.** The silver Mac will export the authoritative schemas and value ranges (handoff §5, step 3). Already-known differences:
  - delay_events v3 uses `line_no`, `sent_date`, `qty_used`, `date_status`, `match_level`, `match_confidence` and `event_scope` (line / order)
  - BOM tables (distbas / movdis / artico subset) and Cyberplan pegging need adding
  - supplier × item lead times (p50/p80) need adding
- **Silver exports stored (29 Oct, later).** `docs/silver/2026-10-29/` holds the silver Mac's CLAUDE.md, project-state, full handoff, generated contract and dictionary, exactly as received.
  - `docs/data-dictionary.md` is replaced by the silver version (a superset: adds §8 BOM, §9 delay events, §10 Cyberplan).
  - `docs/data-contract.md` is now v2: silver's generated contract verbatim (authoritative), plus app-side rules (replay, validation, missing tables, facts that shape the engine).
  - The app's 28 Oct draft is moved to `docs/archive/`.
- **Assumptions recorded in the contract (B2/B3), to confirm:**
  - `customer_lines.d_confirmed` is treated as known from the order date (the export has no confirmation date).
  - `supplier_item_leadtimes` is not replay-safe.
  - The planned production duration is 0 in the export.

## Answers of 29 Oct (evening)
- **`.env` uses synthetic data.** `DATA_DIR` = `services/agent/var/synthetic`. The real folder stays on disk, untouched, for the local replay in the week of 30 Nov. Real-data gate tests skip when `INNOVA_REAL_DATA_DIR` is absent, but they still run on this laptop while the folder exists.
- **`docs/` is committed now.**
  - These stay ignored: `docs/silver/` (contains real account and email IDs) and `docs/screenshots/real/`.
  - The earlier note "docs/ is git-ignored" no longer holds.
- **Production planned dates.** In the export, `d_plan_start = d_plan_end` (duration 0). The engine uses:
  - planned start = the earliest `d_needed` of the order's components
  - planned end = the production order's `d_original` (Cyberplan due date at creation)
  - planned duration = end − start, floored at 0
- **Parked screens** (Inbox, Suppliers, user management) are hidden from the navigation and shortcuts. Their code and tests are kept. Done with the UI task.

## Task 2: synthetic contract package (29 Oct 2026)
- **One schema module** (`contract/schema.py`) is shared by the generator and the package check. A test parses Part A of `docs/data-contract.md` and fails if the code drifts from silver's columns or types. `HUGEINT` is accepted where we write BIGINT.
- **Two synthetic worlds for now.** The legacy dataset still feeds the current screens. The new contract world (`fixtures/chain_*.py`) feeds the impact engine and later the new screens. They share supplier accounts and names but not PO lines. The legacy one goes once the screens read the engine output.
- **How components join production orders.** Components join on the production-order header (`a, s, n`, `production_order` = `H` + year + 8 digits). In the export, the component `r` is the component line, not the production-order line. This matches the Phase 1 finding on real data.
- **Synthetic choices:**
  - production orders have `d_plan_start = d_plan_end = d_order`, as in the export
  - stock projection is one constant free stock per item per snapshot (monthly, plus 13 Jun), 35 days ahead; items with no rows are stock-unknown
  - completion = max(due, last supply receipt + 1 wd)
  - shipment = completion + 2 wd
- **Synthetic accounts changed.** Three synthetic supplier accounts (values removed on 11 Nov 2026: they are real accounts) were the same as real accounts in the results pack. They are now 19019374, 19019640 and 19019901. The intermediary 19013047 stays, as the documented do-not-chase example.
- **Not TDD-first.** The generator was written before its tests; the tests were added in the same step. Recorded honestly.
- **Review follow-ups (29 Oct):**
  - **Orphan links** (delay_events → po_lines, components → production orders on `a, s, n`, prod_to_customer → production orders and customer lines) are **warnings**, not errors: the real export may hold a few. Revisit once silver's package is checked.
  - **Integer types are strict:** BIGINT/HUGEINT for 64-bit, INTEGER for 32-bit.
  - **Synthetic stock** is one constant per item, valid at the anchor snapshot. The covered case is sized from the whole year's demand, so earlier snapshots "know" later demand. Use stock only from the anchor snapshot in tests, until silver or Innova defines a real projection.
  - **Background delay events (backtest material):**
    - announced date = receipt −12…+4 days, so it is imperfect
    - one on-time confirmation for every four delays
    - still drawn mostly from lines that did arrive late, so keep synthetic backtest numbers for plumbing checks only, never as results
  - **Seeds:** the contract package has its own `--chain-seed` (default 7). The legacy dataset keeps `--seed` (default 42).

## 30 Oct package from silver and plan answers (30 Oct 2026)
- **Stored as received** in `docs/silver/2026-10-30/` (git-ignored): CLAUDE.md, docs, pipeline scripts, results, prompt, answers.
- **Working docs updated:**
  - `docs/handoff-2026-10-30.md` (new)
  - `docs/data-dictionary.md` (adds §11–13)
  - `docs/data-contract.md` → **v3**: Part A is silver's 30 Oct contract, which now includes `supply_demand_links.links`, `impact_links` and `impact_events`. Part B has the stable-date rule, extra-shortage attribution, link priority, and the tables still missing.
- **CLAUDE.md "The chain"** is rewritten from the reference code (handoff §3). Changes from 29 Oct:
  - need date = production `d_original` − 1 (replaces "earliest component `d_needed`")
  - customer due = `d_original`, else requested
  - delay counted as the extra shortage vs a baseline
  - proposals `accept` / `ask_partial` / `chase_and_reconfirm_customers` / `chase`, with priority = (1 + late lines)(1 + max delay)/days to need
  - no T terms in Phase 0
  - real data never comes to this laptop: the planned local replay of 30 Nov is cancelled
- **Agent plan approved** with 7 changes (see the top of `docs/agent-plan.md`):
  - ContractData only
  - assistant panel in scope
  - new `run_daily_triage` tool
- **Proposal value.** The stored value is silver's `chase_and_reconfirm_customers`. The answers file says `chase_reconfirm`; it is used only as the short UI label, so the stored value keeps output parity.

## 31 Oct package from silver; contract schema export; Phase 0 start (31 Oct 2026)
- **Stored as received** in `docs/silver/2026-10-31/` (git-ignored): prompt, impact evidence (30–31 Oct), risk-through-chain plan, 3 aggregate CSVs.
- **Answers confirmed:** GO for Phase 0; silver exports the full contract package (`RealPathsData` dropped); T terms come as a table; the assistant panel + LLM loop are in scope for 23–28 Nov (cut the loop first, never the panel).
- **New product decision (silver evidence, Apr–Dec 2025):** the email agent alone catches 11.7 % of supplier-caused late customer lines, the risk model 11.4 % (top 50/week) with little overlap; together 22 % (29 % at p ≥ 0.6), and the risk list warns a median 44–56 days before the customer due date. So the **risk model becomes a second input**: a `risk_scores` table (a, s, n, r, as_of, p_late, expected_slip_days, top_reasons), synthetic scores in the generator, and predicted-late lines through the same impact chain; Today shows one list marked announced / predicted. Scheduled 16–21 Nov, after parity. No code before Phase 0 is done.
- **Contract schema export.** `docs/contract_v3_schema.md` is generated from `contract/schema.py` by `innova-agent contract-schema` (schema only, no data) and a test keeps it current. Silver writes the real package from it.
- **`contract_version` is now `"3"`**, equal to the document revision, so the manifest and the doc say the same thing. The synthetic package was regenerated.
- **UI guide:** `docs/ui-guide/Supplier-Followup-UI-Guide.pdf` is committed (synthetic screenshots only, 3.9 MB, one-off).
- **Phase 0 plan:** `docs/phase0-plan.md`. Rule: port, do not improve. Post-parity improvements logged there: the `prodlt` hindsight filter, the phantom flag ignored by the where-used climb, the received-qty deduction disabled, components joined on the header `(a, s, n)`.

## Phase 0 port: what the reference does that we kept for parity (31 Oct 2026)
Ported as is, each marked `# reference:` in `services/agent/src/innova_agent/reference/`. Candidates for separate post-parity steps, each with its own tests and a silver re-run:
- **Links.** `prodlt` (median production lead time for BOM demand) selects orders with `d_completed <= d_original + 7`: a final value. The where-used climb ignores `db_fantasma` (an `N` sub-assembly is climbed through like a phantom kit). `other_supply` uses the full line qty (the received deduction is multiplied by 0). `po_head` takes `any_value(item)` per header `(a, s, n)`. A production order pegged to several customer lines multiplies link rows. `need_date_final = min(d_needed)` is carried as an output column only.
- **Impact.** Every link row is a demand: a production order with two customer lines consumes its `qty_needed` twice in the allocation. A zero-qty demand gets its own need date only while cumulative demand is still 0. Level-1 rows without a need date are dropped; BOM rows at any level count as level-1 demands. Propagation stops at the first empty level. Risk mode truncates p80 toward zero and treats negative or missing p80 as 0. `partial_qty` / `partial_by` are written on every proposal. `customer_lines_hit` counts a `(None, None, None)` line once.
- **Deliberate divergences (documented in code):** the reference raises on an event whose links all lack a need date; the port returns an accept row with `max_delay_days = 0`. Outputs are `ORDER BY`-ed (events by id, links by all columns) because DuckDB's parallel row order is not stable; the row set is unchanged. Dates are DATE where the reference's pandas output has TIMESTAMP; `compare.py` normalises both.
- **Invariant dropped:** "cover dates ≥ as_of" is false by construction (the baseline cover is the delayed line's original date, often before the email). The other 25 invariants run on every `run_reference`.
- **Synthetic data gaps found by the tests:** no level-2 as-built demand exists (no production order makes a kit or sub-assembly), the `pegging_disagrees` and `non_phantom_bom` cases are not reached by any event's as_of, and no already-shipped linked line exists. The tests build those on copies of the package; the generator should gain them (post-parity, small).
- **Review additions (31 Oct, python-reviewer):**
  - `prodlt` also reads `d_plan_start` (the launch date, a final value) for the lead time, not only `d_completed`. Post-parity: restrict it to orders released by as_of and use stable dates.
  - Every join on codes uses `upper(trim())` (the contract rule); the reference does so only for BOM joins. On real data with inconsistent case or whitespace the event or link count can differ from the reference; the report's `events` count and the compare's alignment section show it.
  - Allocation tie-break: the reference orders equal need dates by DuckDB's physical row order, which is not stable; the port orders by all link columns. Demands with the same need date and partial cover can get different cover dates. The report counts the events with tied need dates so residual differences can be explained.
  - A null BOM `qty_per` (from `TRY_CAST`) is NaN in the reference (poisons the allocation for that event) and 0 in the port. The contract's required-column checks make it unlikely.
  - `compare.py` now checks every shared column and reports event misalignment (as_of / item differing on the same event_id); `impact-run` writes the outputs and the report before the invariant gate raises, so silver always gets diagnostics back; `--out` under the data dir is refused and `--aggregates-only` skips the row-level files.

## bom_line key with md_riga; links outside the package (31 Oct 2026, #20, #8)
- **`bom_line` key = `(md_coddb, md_codfigli, md_dtinval, md_riga)`.** The real data holds the same child twice in one BOM with the same validity (110 groups, 223 rows; 37 differ in quantity). The reference engine reads every row and the where-used keeps the largest quantity per top item, so the rows are never deduplicated: `md_riga` (the BOM line number, text as exported, required) makes the key unique. The generator adds product `PD0852AA` with one child twice; it is created after the demand is built so it is never ordered and the rest of the synthetic world is unchanged.
- **`prod_to_customer` links to customer lines outside the package** (0.9 % of the real links: orders before the export window or lines missing from their order) stay: the production order is a demand, the customer fields are null, the line is never counted as late. The reader keeps reporting them as a warning. A synthetic case for it is still to add (post-parity, with the other generator gaps).

## ChainData protocol, the nine tools, risk_scores (31 Oct 2026, #11 groundwork, #3)
- **`ChainData` (`data/base.py`) is one method per question, as of a date.** A PO line counts when `d_order <= as_of` and is open while `d_received` is null or later; receipt fields are blanked while the receipt is not known; end-state fields (`d_due`, `date_changed`, `date_pushed_out`, `days_moved`) are never served; stock comes from the latest snapshot on or before `as_of`; `risk_scores` from the latest scoring date on or before it. Events, their demands and the other supply are the reference engine's own tables (`reference.links`), built once per package and served per event: the adapter adds no engine logic. `ContractData` is the only adapter (silver exports the real data in the contract format; `RealPathsData` was dropped on 31 Oct).
- **Tools are `run(ctx, input) -> output`** with Pydantic models (`tools/models.py`); `ToolContext` carries the data, the LLM provider (fake in tests), the decision log and the engine config, because two tools need more than data (`draft_supplier_email` the provider, `log_decision` the audit log). The registry validates the payload, records a trace (tool, input hash, output hash, duration: never the payload) and turns a failure into a typed error record, so the assistant loop never sees an exception.
- **No truth column leaves a tool.** `t_po_received`, `t_prod_completed`, `t_customer_shipped` are backtest-only; the tool outputs drop them and a test checks every output. The pipeline (#11) adds them back from `links` for the backtest report only.
- **`impact` what-if uses the engine's own split fields.** An arrival override (one or two parts) is written into a copy of the event row (`new_date`, `qty_now/date_now`, `qty_later/date_later`, `split_status`, `date_kind = arrival`) and `impact_event` runs unchanged. More than two parts is not supported: neither is it by the reference.
- **`propose_action` keeps the reference proposal.** The action is the engine's `proposal`; the tool adds urgency and a trace. Urgency (CLAUDE.md "The chain"): High = a customer line is late; Medium = production hit with customers OK, or demand exists and the supplier's late share (> 7 days, received before as_of) is ≥ 0.5; Low = otherwise. The 0.5 is a named constant; Innova sets the thresholds.
- **`supplier_history`** counts only lines received before `as_of`; late = received > 7 days after `d_original` (the backtest's definition); the p80 re-slip is `reference.impact.reslip`, the same number the risk arrival mode uses.
- **`draft_supplier_email` refuses** on medium link confidence ("link by hand") and on `accept`; otherwise template → provider rewording → `drafting.check_rephrase` (every number-bearing token must survive). Draft only, never sent.
- **`risk_scores` shape** = silver's five fields: key `(as_of, a, s, n, r)`, `p_late` (required, probability of > 7 days late), `expected_slip_days`, `top_reasons` (up to three feature names, `;`-joined). Optional table: absent = email delays only. The synthetic generator scores every open PO line on every Monday with a per-row seeded draw (the shared rng is untouched, so every other table is unchanged) and forces one `risk_predicted` case (p = 0.85 at the anchor Monday, no delay email) for the predicted-late path of #11. `model_version` waits for silver's export definition.
- **Review notes (31 Oct).** (1) A what-if override in `with_slip` mode still gets the supplier's p80 re-slip added: the given date is the supplier's hypothesis, the mode is the planner's caution; `announced` takes the parts literally. (2) `closed_flag` is blanked with the receipt fields while `d_received > as_of`: the export closes a line on its receipt, so the flag is hindsight until then. (3) The forced `risk_predicted` row has `expected_slip_days` 17.8 (`round(0.85 × 21, 1)`), one formula for every row.

## Parity fixes agreed with silver (2 Nov 2026, #10)
First parity run (`cf18eb1`, real 816 events): announced 315 / 294 vs 314 / 293, proposals 501 / 226 / 68 / 21 vs 502 / 228 / 65 / 21; risk 424 / 390 vs 423 / 389; every invariant passed; `contract-check` on the real package passed (`md_riga` as text). Three changes:
- **`impact-compare` joins `impact_links` on `need_item` too.** A parent order needing two children gives two level-2 rows with the same `(pa, ps, pn, ca, cn, cr)`; without `need_item` they were paired crosswise (103,594 joined rows for 100,076 on each side).
- **Deterministic tie-break, both sides.** Level-1 / BOM demands are allocated in the order `(need_date, level, pa, ps, pn, pr, ca, cn, cr)`, nulls last (`reference.impact.DEMAND_ORDER`); supplies in `(date, qty)` order (`allocate` sorts the tuples). Silver re-runs its reference with exactly this rule into `impact_v0b*`; the port no longer depends on the links' row order. The report's tied-need-date count stays as a diagnostic.
- **Other open PO lines keep their full quantity** (`qty - qty_received * 0`), partly received or not. The port already did this (`reference.links.other_supply`, marked `# reference:`); it stays until both sides change it together, post-parity.

## risk_scores: two scored sets and the model version (2 Nov 2026, #3)
- Silver's real export (risk model v2, 1 Nov) carries `scored_by` and `model_version`. Key is now `(as_of, a, s, n, r, scored_by)`: one line and week can be scored by both sets. `tuned_train_only` is the honest replay set (Apr–Dec 2025, weeks outside training). `v2_final_in_sample` covers every week, in-sample.
- **The app reads the honest set by default** (`RISK_SCORED_BY`, `ChainData.risk_scores(as_of, scored_by=HONEST_SET)`), so the 2025 replay and the demo never show in-sample scores. Settings `RISK_TOP_K` = 50 and `RISK_P_MIN` = 0.6 choose the predicted-late lines (#11).
- Synthetic scores now write both sets (the honest set from April, small extra noise), with `expected_slip_days = p × 14` to match the real median of about 4.

## Daily pipeline and the 20 eval cases (2 Nov 2026, #11)
- **`run_daily_triage(data, as_of, options)` is fixed code.** Triage (`read_email`, `find_po_line`) per email sent on `as_of`, then the chain per event in `PIPELINE_TOOL_ORDER`, every call through `registry.call` (traced). A tool error inside the run raises `PipelineError`: in fixed code it is a bug, not a branch. The email's link confidence is the lowest of its candidates (no candidate = low); below high = link by hand, no draft.
- **Predicted-late lines are pseudo-events run by the ported engine.** The week's `risk_scores` list (latest Monday on or before `as_of`, honest set by default; `top_k` = first k rows, or `p_min`) minus lines not open at `as_of` (received, not yet ordered, open qty 0) and lines with a delay email sent on or before `as_of`. Each becomes an `events`-shaped row (`event_id` = 1,000,000 + rank, `email_id` = `risk:<Monday>`, `as_of` = the run day, `new_date` = `d_original` + max(ceil(expected_slip_days), 1) days: **our estimate**, never an ERP date). `ChainData.engine_tables_for(rows)` runs `build_links` + `other_supply` on them; the package's own event tables are built first and kept as rows, so they do not change (tested). `WithPseudoEvents` answers the tools for pseudo ids. `top_k` is applied before the open/announced filter, so a week may give fewer than k items.
- **Run tables.** `impact_events` / `impact_links` of a run are rebuilt from each item's `ImpactOutput` in the engine shapes, pseudo-events included; `t_*` columns are null (the truth stays in the backtest).
- **Eval cases (`evals/delay_cases.jsonl`, `make eval-cases`).** 15 named = the generator cases exercised by an event: the 12 with an email (first event of the email), `risk_predicted` (predicted at its anchor), then cases matched on an item (`bom_version`, `unit_mismatch`; `duplicate_bom_child` is the 16th and is cut). 5 new: `no_demand` is a **predicted** line (the default package has no announced event without demand); `medium_poor_supplier` and `low_confidence_link` run on **package copies** (`pipeline/case_copies.py`): the default package has no supplier with late share >= 0.5 and its only medium-confidence event is the named `medium_confidence` case. `copy:poor_supplier` moves `d_original` of the supplier's lines received before the email to receipt - 8 days (the event's impact is unchanged, tested); `copy:low_confidence` sets one event's `match_confidence` to medium (an action that would draft, so the case shows the draft withheld). The 0.5 constant is unchanged. `.gitignore` allows `evals/delay_cases.jsonl` only (synthetic, seed 7).
- **Review note (2 Nov): a predicted arrival is never before the day after `as_of`.** An overdue open line got `d_original + slip` in the past, which the engine reads as already arrived and so under-states the impact. The estimate is now `max(d_original + slip, as_of + 1 day)`. The 20 cases are unchanged by this.
- **The anchor day is dominated by predictions** (synthetic: 5 announced and 40 predicted items, 26 of them High). The Today screen (#12) needs the announced/predicted mark to be prominent, and the top-k / p_min thresholds may need tuning on real data.

## Dashboard on the impact-events API (2 Nov 2026, #12, first part)
- **Today = the day's run only** (`GET /ui/events`), in the API ranking; the urgency filter is applied in the page and keeps that order. The old Today blocks (KPI tiles, Approve now, At risk this week, Waiting on supplier) are gone: they came from the legacy `/today` read model, not from the engine.
- **as_of after the export date** (the default "today" on synthetic data): Today says "The data ends on <export_date>" with a link to that day, instead of an empty list or a 422. The page never clamps the date by itself.
- **Decisions: planners and admins, as for follow-ups**; controllers read (the role rename comes later). Edit and reject need a reason, accept does not (the API allows an empty reason; the rule lives in the UI and the server action).
- **Decision log read endpoint** `GET /ui/events/{key}/decisions` (new, `api/events.py`): filtered on event id **and** `details.as_of` = the day, because a predicted event id is a rank of the day's list and means another PO line on another day.
- **Impact tree**: a level n+1 link hangs under the level-n link whose `prod_item` it needs (`need_item`); a link without such a parent is shown as a root, never dropped.
- **E2E data**: `make test-e2e` / `make screenshots` regenerate the synthetic data dir when `contract/risk_scores.parquet` is missing (an older seed had no predicted items).

## Evidence simulations (2 Nov 2026, #22)
- **Truth for scoring** is read directly from `customer_lines` and `po_lines`, using the reference backtest's definitions: late means more than 7 days after the customer due date or the PO `d_original`; unshipped or unreceived means not late. It is used only to score, never as input. Precision counts item-days.
- **The replay confirms the known hindsight leak in the port.** The `prodlt` filter on `d_completed` (Phase 0 quirks above) moves BOM need dates. The "truth never feeds the run" test therefore shuffles every truth date except `d_completed`, with a comment. Fixing `prodlt` stays a post-parity step on both sides.
- **The costs file is placeholders** (`config/costs.example.yaml`). Innova supplies the real figures (#15). Synthetic outputs are not evidence: only silver's run on the real package goes into the numbers register (#14).
- **E2E flake (2 Nov).** One Playwright failure in six runs coincided with the local Postgres container restarting ("the database system is shutting down"). Five clean runs followed after `make db-up`. No test was changed for it.

## Assistant panel, rule-based first (2 Nov 2026)
- **Rule-based before any LLM.** `POST /ui/events/{key}/assistant` answers "why / what if / which customers" with the plan's fallback path (§4 flow 3): keyword router (en/it, accent-insensitive; specific phrases first, so "why … if …" stays a why) → fixed tool sequence through `registry.call` → it/en template. The LLM loop comes later and only adds wording and tool choice on top; this path stays as its fallback.
- **One validator for both.** `assistant/validate.py` checks every number-bearing token of an answer (dates normalised to ISO, `a/b/c` codes part by part) against the tool outputs' `model_dump()` (numbers in the template format, dates, digit tokens of strings such as the engine's reason and trace), plus 0–10 and the "N more" count. The templates pass by construction (tested); the LLM loop will reuse `check()` and fall back to the template on a miss.
- **A what-if is computed by the tools, never by a model.** The parser only turns the question into arrival parts (share on the date, rest at the current expected arrival); `impact(arrivals=…)` and `propose_action` give the numbers. The what-if impact runs in `announced` mode so the given dates are taken as arrivals (no ship days, no re-slip added on top); "now" is the day's run in the page's mode.
- **"Why" and the what-if's "now" reuse the day's run outputs** (impact, supply, supplier history) as inputs to `propose_action`, shown by reference in `tools_called`, rather than calling those tools again.
- **The engine's reason and trace lines stay in English** inside the Italian template (they are engine output, quoted as written).
- **Anyone who can open the event can ask** (controllers too): the endpoint is read-only.

## Assistant model loop behind the provider interface (2026-11-02, #12)
- **Off by default.** `ASSISTANT_MODE=rules` (default) | `llm`. The endpoint runs the model loop only when `ASSISTANT_MODE=llm` **and** `LLM_PROVIDER=ollama`; anything else is the rule-based path, so e2e and the demo do not change. An explicit `what_if` form body always takes the rules (its fields are exact; the model would only re-derive them).
- **Interface.** A separate `ChatProvider` protocol (`chat(messages, tools, timeout_s) -> ChatReply`), so the existing rephrase-only test providers still type-check. `OllamaProvider.chat` = one `POST {OLLAMA_URL}/api/chat`, `stream: false`, `temperature: 0`, tools in the function format. `FakeProvider.chat` answers nothing (no text, no tool call), so the loop always falls back to the rules. `ScriptedProvider` (`llm/scripted.py`) replays a script for tests and evals.
- **Tool whitelist.** The model sees only the read-only tools: `read_email`, `find_po_line`, `expected_arrival`, `stock_and_supply`, `impact`, `supplier_history`, `propose_action`. `draft_supplier_email` and `log_decision` are never offered, and asking for them ends the loop. `propose_action` takes a whole impact output, so the model names one instead (`impact: "latest" | "day"`); the loop builds the payload from the latest impact of the answer (or the day's) plus the day's supply and supplier history, like the rules do.
- **Scope guard (conservative).** Tool arguments must validate with the tool's input model, and stay on the item: `event_id` and `email_id` equal to the item's, any `as_of` on or before the replay day. Otherwise `bad_args`. A tool's own refusal (e.g. unknown supplier) goes back to the model as a JSON tool message, not a fallback; the numbers check still guards the final text.
- **Limits.** `ASSISTANT_LLM_MAX_TOOLS=6` tool calls (the 7th ends the loop), `ASSISTANT_LLM_TIMEOUT_S=30` s wall clock for the whole answer; each provider call gets the remaining budget as its HTTP timeout. The API's DuckDB lock is held per tool call, never while the model runs, so a slow model does not block the other screens.
- **Fallback rules.** timeout, provider error, too many tools, forbidden tool, unknown tool, bad args, empty answer, or a failed numbers check (`validate.check` over every tool output of the loop plus the day's item outputs: event, arrival, supply, impact, supplier, proposal, predicted line, as_of) → the rule-based `answer()`, with `fallback_reason` and `model` set. A model answer has `source: "llm"`, `facts: {}` and `tools_called` = the model's own calls.
- **Evals.** `evals/assistant_tools.jsonl`: 11 hand-written cases on the synthetic anchor day 2025-06-16 (why / what if / which customers, it and en, announced and predicted). `innova-agent eval-assistant` (`make eval-assistant`) reports per case the tools vs expected, kind, language, numbers check, fallback and latency, then aggregates. `--provider scripted` builds a deterministic script from `expected_tools`, so it passes on this laptop; `--provider ollama` is refused unless `LLM_PROVIDER=ollama`.
- **Real qwen2.5:14b check: run on silver when GPU free** (`make eval-assistant PROVIDER=ollama` with `LLM_PROVIDER=ollama ASSISTANT_MODE=llm`). It has not been run: no LLM runs on this laptop. The prompt, the tool schemas (pydantic JSON schemas with `$defs`) and the 30 s budget are untested against the real model.

## Demo mode (2026-11-02, #12)
- **Question: how does a demo "reset" clear decisions when the audit log is append-only?** Choice: an append-only **marker** row (`entity_type = "demo"`, `action = "demo_reset"`, details = the demo cases' `event_id` + `as_of`). The decision log hides decisions on a named item of that day logged before the latest marker naming it, and **only when the package is synthetic**. Why: the app's DB role may only SELECT/INSERT on `audit_log` and a trigger rejects UPDATE/DELETE; a separate clearable decision table would split the audit trail. Every decision row stays in the log (tested in pytest and e2e); on a real package a marker never hides anything.
- **Scope of the reset = the demo cases only** (their item on their day), not every decision on the synthetic package: the issue asks to clear the demo's own side effects. The replay day is not stored anywhere (it lives in `?as_of=`), so "reset the day" = go back to the anchor in the URL.
- **Demo cases are derived from the package, not hard-coded** (`GET /ui/demo-cases`, `innova_agent/demo.py`): anchor = busiest 2025 day of announced emails (synthetic: 2025-06-16, the e2e anchor); each role takes the first matching item of the day's ranking not already taken (announced drafted / predicted / High with most customer lines late / accept with no demand hit). Synthetic picks: `announced-22`, `predicted-1000002`, `predicted-1000006` (7 customer lines late), `announced-25`, all on 2025-06-16. A pytest checks each case still has its role on its day's list, so a generator change shows up as a failing test, not a wrong demo.
- **Demo mode = `?demo=1` on Today, and only on a synthetic package** (no env flag: one switch fewer). A "Demo mode" link shows on synthetic data only. In demo mode the replay day is kept in the 2025 window (≤ export date, ≤ today): a day outside it redirects to the anchor. The event detail keeps `demo=1` on its back link.
- **Who may reset: planners and admins** (the roles that log decisions); controllers see the demo cases but no reset button. Both endpoints answer 409 on a real package.

## Real-size performance (2026-11-02, perf issue; details and numbers in docs/perf.md)
- **Question: how to test at Innova's size with synthetic data only?** Choice: a second generator, `seed-synthetic --scale real [--scale-factor F]` (`fixtures/chain_scale.py`), written in DuckDB SQL with seeded hashes (deterministic, ~3 s for 4.4M component rows), into the git-ignored `services/agent/var/synthetic-real/`. It writes the contract package only (no analytics store, no named cases). Why: the small package's named cases are what the engine tests rely on, and they must not move. The default scale and the small package are unchanged.
- **Load the contract package into DuckDB memory** (`open_contract(materialize=True)`, the default) instead of parquet views. Why: the sub-assembly climb re-read 4.3M parquet rows per join (10.5 s, 4.3 GB peak). In memory: 0.13 s, 1.1 GB. Same rows in file order, and the engine SQL is not touched. Cost: ~1.1–1.4 GB resident at real size, well inside the 32 GB on-prem minimum. `materialize=False` stays as the baseline for the equality tests.
- **Per-line reads use normalised, sorted copies** (`data/lookup.py`) with the same SQL text, plus per-package memos (a supplier's received lines, stock per item and day, risk lists, pseudo-event engine tables, LRU 64). `ContractData(fast=False)` keeps the former path, and the equality tests compare the two. The package is read-only for the life of a `ContractData` (the API opens a new one per data version), so the memos never go stale.
- **Assistant on a predicted item**: the engine tables come from the day's whole selection (memo hit), then are cut to the item's event. This relies on the links step treating each event on its own. A test checks it against the item run alone, answers included.
- **`/links` paging is optional and additive** (`offset`, `limit` ≤ 5000, `total`; the default is every link). Why: even the largest event (1,884 links) serves in 5 ms, so the web is unchanged. `/ui/events` is not paged (≤ 64 items per day).
- **Assumption:** silver's real export has about the same shape as the synthetic one (row counts given by Munir; component popularity as a power law). The bench should be run once on silver (`make bench` with `REAL_DIR` = the real package; it writes aggregates only) to confirm.

## Nightly jobs: export, extract, score (2026-11-02, #23)
- **One CLI job, three steps, one package swap.** `innova-agent nightly` (`make nightly CONFIG=…`) runs export → extract → score in that order and builds each night's package in a new folder under `output_root/packages/`. `current` (the app's `DATA_DIR`) moves to the new folder by `os.replace` of a fresh relative symlink, only after every step passed and the contract check is clean. The first failure deletes the new folder and keeps yesterday's. A real folder named `current` is never replaced. Details: `docs/nightly.md`.
- **The extraction store stays outside the package.** Extract writes `extraction/extract.duckdb` (insert-only, keyed by message-id) and never changes the package. Turning usable lines into contract `delay_events` rows needs silver's full matching: sender supplier tag, relink rules, order-level events. Until then `delay_events` comes from a view of silver's output.
- **Read-only source, enforced twice.** The connection is read-only: DuckDB `read_only=True`, Postgres `SET TRANSACTION READ ONLY` with rollback, SQLite `query_only`. On top of that, a guard lets only single SELECT/WITH statements through, with no write or session keyword. Dialects without a read-only switch (e.g. mssql) are refused unless the config states `trust_readonly_login: true`: the most conservative choice that still works with a SELECT-only login from IT.
- **Prompt difference.** The repo's copy of silver's v3 system prompt has the three example PO numbers replaced by invented ones, so no real order number enters the repo. `system_prompt_file` lets silver run its exact text. Everything else is ported verbatim: schema, enums, cut, user-prompt layout, Ollama options.
- **Provider interface.** A third protocol, `JsonExtractor.extract_json(system, user, schema, timeout_s) -> str`, joins `LLMProvider` and `ChatProvider`:
  - Ollama: `/api/chat` with `format` = schema
  - Fake: a valid reading with no facts, so nothing is ever invented
  - `ScriptedExtractor`: tests
  The existing protocols are unchanged.
- **Failures are codes, not text.** A failed reading stores `provider_error:<Class>`, `invalid_json`, `invalid_output:<field>/<type>`, `missing_date` or `error:<Class>`, never the exception text (silver stores `str(exc)[:200]`, which can quote the email). Failures are retried up to `max_attempts` (default 3), where silver retries forever: a poisoned email should not cost GPU time every night.
- **Silver quirk kept for parity:** `parse_order("456 del 23/01/2025")` returns year 2023, number 1, because the `YY/N` rule matches the order date's "23/01" first. Kept so the port gives silver's outputs; to report to silver (it lowers `llm_order` matches on that wording).
- **Model card format (ours).** Silver has no card file yet. The card is JSON: `model_version`, `booster` (xgboost JSON), `calibrator` (joblib `IsotonicRegression`), optional `regressor`, `features` (input order) and `categories` (training category order, so the job encodes categoricals itself as `feature_types = "c"`). Without a regressor, `expected_slip_days` is null (the contract allows it).
- **Pickle safety.** joblib loading runs code, but silver's training saves the calibrator that way. The job loads only the card's files and refuses any that is writable by group or others.
- **Features: model A only.** The 22 BASE features of `train_asof.py` are mirrored. A card listing anything else (e.g. model B's `em_*`) is refused with the list.
- **Receipt features.** Receipts by `t` are exact only when `t` is on or after the export date. Earlier, n = 1 if the first receipt is on or before `t`, and the fraction is null after a first receipt. No end-state value is used in a replay.
- **Open lines** = ordered by `t` and not fully received by `t`, excluding never-received lines closed `S` (data dictionary rule). Overdue lines are skipped by default (train_asof's main task).
- **Weekly and idempotent.** Scores are written for the Monday of `as_of`'s week. Rows for (Monday, `scored_by`) replace earlier ones; on other weekdays the week is scored only if missing. When the export has no `risk_scores` view, the previous package's scores are carried forward, so the weekly history survives the nightly re-export.
- **Dependencies:** `xgboost`, `scikit-learn`, `joblib` as the optional extra `risk` (and in the dev group for tests). `make nightly` runs with `--extra risk`. On macOS xgboost needs the OpenMP runtime: `brew install libomp` was installed on this laptop for the tests, and silver needs the same.
- **IMAP / Graph** are stubs (TODO) until IT grants read-only mailbox access. mbox and maildir work today; mbox is read `rb`, because `mailbox.mbox` opens `rb+`.

## Italian UI by default, English on a toggle (2026-11-03, #12)
- **Question: next-intl or our own dictionary?** Choice: a small typed dictionary (`apps/web/src/lib/i18n/`), no new dependency. Why: two languages, no routing by locale (URLs stay shareable as they are), and the App Router setup already reads cookies on the server. `en.ts` is the union of area files (`messages/<area>.ts`); every area's `it` is typed `AreaMessages<typeof en>`, so a missing or extra Italian key fails `tsc`. A unit test also checks that both languages have the same keys and the same `{placeholders}`.
- **The choice lives in a cookie** (`innova_lang`, 1 year, `SameSite=Lax`, not httpOnly because the toggle writes it). Server components and server actions read it (`getT()`); the root layout passes the locale to a client context (`useT()`), so server and client render the same text. Anything other than `it`/`en` in the cookie (missing, tampered) gives Italian. The toggle (IT/EN in the top bar) writes the cookie and calls `router.refresh()`.
- **Dates are dd/mm/yyyy in both languages**, always with the year (the old "12 Mar" form dropped the year). Weekday names, the calendar (react-day-picker `it` locale) and times follow the language; times are Europe/Rome. **Numbers**: Italian `1.234,5` (grouping forced also for 4-digit numbers, as planners write them), English `1,234.5`. All formatting is in one module, `lib/format.ts`; `lib/dates.ts` and the ad-hoc `toLocaleString("en-GB")` / `toFixed` calls are gone.
- **Machine values stay machine values.** The agent API still returns `High`, `chase_and_reconfirm_customers`, `announced`, `mrp`…; the web maps them to labels (`urgency.*`, `proposal.*`, `source.*`, `linkSource.*`, `plannerAction.*`, `state.*`). Values read back from the audit log that the dictionary does not know pass through unchanged. Reject reasons of follow-ups are stored in English as before (they go to the agent); only their label is translated.
- **Not translated: texts the agent writes.** The proposal's `reason` and `trace`, the predicted item's `top_reasons`, the demo cases' `label`, the follow-up and supplier drafts, and the agent's CSV export headers come as the agent writes them. Translating them belongs in the agent (drafts: step 4 of #12). `p_late` keeps its name in both languages (it is the model's term).
- **Assistant language.** The suggestion buttons send their label in the UI language ("Perché questa urgenza?"), and the what-if question is built in it, so the router answers in that language. The request also carries the UI language as `lang`: the agent uses it only when the question is ambiguous (as many Italian as English marker words, e.g. a bare date); a question clearly in one language is still answered in that language. Absent `lang` = English, as before. No engine, pipeline or tool output changed.
- **Shared display components became client components** (`StatePill`, `RelDate`, `GapBadge`, `RiskBar`, `TickField`, `KpiTile`, the event badges, the line detail view) so they can read the language from context wherever they are rendered; the impact tree stays a server component (`getT()`).
- **Tests.** Most Playwright specs start with the EN cookie (`storageState` in `playwright.config.ts`), so their English assertions keep working; only date assertions changed to dd/mm/yyyy. `e2e/i18n.spec.ts` starts without a cookie and checks the Italian default (Today, event detail, dd/mm/yyyy, `1,50`-style numbers, the assistant answering in Italian) and the toggle (switch, remembered after reload, switch back). `make screenshots` takes `LANG=it|en` (default `it`; English shots keep the old folder, Italian ones go to `<set>-it`).

## Supplier drafts per action and language (2026-11-03, #12)
- **One draft per action and language** (`tools/draft_supplier_email.py`): `chase`, `ask_partial`, `chase_and_reconfirm_customers` in Italian and English; `accept` has none. Facts only from tool outputs: PO number and line, item, quantity, original date, announced date, partial quantity and date, the count of customer order lines hit (no customer name or code ever goes to a supplier), our requested date. Dates are dd/mm/yyyy in both languages, numbers in the validator's plain format (`25`, `7.5`) so the numbers check can read them.
- **"Our requested date"** = the earliest need date of a hit level-1 demand, used only when it falls after the email date and before the new arrival; otherwise the draft asks for the earliest possible date. Why: it is the date the shortage starts, it comes from the impact links, and a date in the past or after the announced one would be a meaningless request. Assumption to confirm with the buyers.
- **Predicted items**: the draft says "by our estimate the delivery may be late" and gives no date of ours (the supplier never announced one).
- **Numbers check on every draft**: after the template (and any LLM rewording, still checked by `check_rephrase`), `assistant/validate.unknown_numbers` runs on subject + body against the proposal, the event, the impact and the PO number (the display form of the event's PO key). Any unknown token refuses the draft (`numbers check failed`) instead of showing it.
- **Drafts come from a new endpoint** `GET /ui/events/{key}/draft?lang=` that calls the tool through the registry on the day's item, with the impact as a new optional tool input. The daily run's own `draft` is left as it is (pipeline untouched); the tool's templates are shared, so its text changed too. The event detail fetches both languages and switches instantly.
- **Draft language default**: the supplier's language if the data knows it (the contract has no such field yet), else the UI language. The switch is on the draft box.
- **Copy / Open in mail app**: Copy puts subject + blank line + body on the clipboard; Open is a `mailto:` link with subject and body and **no recipient** (no supplier address in the contract). No send button anywhere. Each use appends a `draft_copied` / `draft_opened` audit row (`POST /ui/events/{key}/draft-use`: key, as_of, proposal, language, actor; no draft text). A failed log shows a small warning and does not block the copy.

## Exports of Today and the decision log, CSV and PDF (2026-11-03, #12)
- **Built by the agent, streamed by the web.** `GET /ui/exports/today.{csv|pdf}` and `/ui/exports/decisions.{csv|pdf}` (`api/exports.py`, package `exports/`), internal token as every `/ui` endpoint; the web route `/api/exports/[kind]` checks the session, validates the query, adds the token and the UI language, and streams the file back. Read-only: the package and the audit log.
- **CSV separator follows the language**: `;` in Italian (Italian Excel uses `,` as the decimal mark and expects `;`), `,` in English; UTF-8 with a BOM so Excel reads accents. One header row only, so the file round-trips through any CSV reader.
- **PDF with fpdf2** (pure Python, added with `uv add fpdf2`; it pulls Pillow). A4 landscape, greys and hairline rules like the app, **Geist** embedded (the app's font, copied from the `geist` npm package with its SIL Open Font License into `exports/fonts/`): the core PDF fonts cannot print `—`, `−` or non-Latin-1 names.
- **Today export = what Today shows**: the run's ranking, the same source and urgency filters and mode, plus the latest planner decision of the day per item (the same demo-reset rule as the event detail). Predicted rows and estimated arrivals say "nostra stima" / "our estimate"; the PDF repeats it in a note.
- **Decision log range** is on the time the decision was logged (Italian calendar days, both ends included), at most 366 days, at most 10,000 rows. Every decision is exported (the demo-reset markers hide decisions only in the event view); predicted keys carry the our-estimate mark. Default range in the UI: the 30 days up to the as_of.
- **Names**: supplier accounts and actors appear in the files, as in the app; nothing about the export content is logged. The UI is an "Export" popover on Today (Today CSV / PDF with the current filters; decision log with from/to dates).

## Agent text in Italian: parallel display fields from the agent (2026-11-03, #12)
- **Question: translate the agent's English strings in the web (pattern map) or in the agent?** Choice: (a), the agent. `api/localize.py` adds `{it, en}` display text next to the untouched machine fields: `text.reason`, `text.trace[]`, `text.top_reasons[]` on `GET /ui/events/{key}`, and `label_text` on the demo cases. Why: the strings come from a handful of templates in the agent (`reference/impact.py` reasons, `tools/propose_action.py` trace lines, `demo.label`), so the templates and their translations live side by side; the web stays a dumb renderer and does not parse English.
- **How**: each template is matched exactly (the fixed reasons by the reference constants, the others by a full-match regex) and re-said from its numbers, with correct plurals in both languages ("1 riga cliente andrebbe in ritardo" / "1 customer line would ship late"; the machine reason still says "1 customer lines"). Dates in reasons become dd/mm/yyyy, quantities and percentages use the language's number format. An unknown string passes through unchanged in both languages, so a new engine message is shown, never hidden. Risk features (`top_reasons`) map to words from a table (synthetic and nightly feature names); unknown names pass through.
- **Machine fields unchanged**: `reference/` and the pipeline/tools are not touched. The API test checks the detail minus `text` equals the run's `DayItem` dump byte for byte, and that `text` equals the helpers' output; the demo test checks `label` is unchanged. Proposal, urgency, priority and reason values are what the parity kit compares, and they are identical.
- **Enum labels stay in the web dictionary** (as before): link confidence `high/medium/low` → alta/media/bassa; demand source `as_built` → "da distinta montata" / "as built", `bom` → "da distinta base" / "BOM"; customer link `as_built` the same; `mrp` stays "pegging MRP" (the planners' term). `p_late` is shown as "Probabilità di ritardo" / "Late probability"; the API field keeps its name.
- **Plurals**: `t.n()` now picks the form with `Intl.PluralRules` (`pluralForm`, folding CLDR `many`/`few` onto the dictionary's `other`); `formatDayCount` uses the same helper. Today's "N righe cliente in ritardo" and the tree's "N fabbisogni" go through it.
- **Demo cards**: the event key (`announced-22`) moved to the card's `title` tooltip; the visible text is the localized label and the day.

## Design critique of the Italian UI (2026-11-03, #12)
- **Today: the emails first.** The day's list is split into "Email di oggi" (announced, always first, with an empty state) and "Previsti in ritardo (nostra stima)" (first 10, "Mostra tutti (N)"). Each keeps the API ranking; rows are grouped by urgency under small headers ("Alta · 3") and the per-row urgency pill became a coloured left edge (Low has none). Why: 5 real emails were buried among 40 model rows. The urgency group header counts the rows shown in that group. j/k walk both sections; the source filter hides the other section; "Mostra tutti" stays open across filter changes. The CSV/PDF export keeps its single ranked order.
- **Event detail: the decision is the hero.** One card, top-right and sticky from `lg` (max height = viewport, scrolls inside), holds urgency, action, the localized reason, the key numbers, the "why" lines, a "Bozza" anchor to the draft box and the Accept / Edit / Reject panel. The PO summary card became one row of facts under the title. DOM order puts the card before the impact tree, so on mobile (and for screen readers) the decision comes first.
- **Counters are filters**, URL-backed: Annunciato / Previsto set `source`, Alta / Media / Bassa toggle `urgency` (multi), Collega a mano sets `link=hand` (new filter, also in `parseTodayFilters`). `aria-pressed` shows the state; "Azzera filtri" clears all three. The urgency dropdown chip is gone (the counters do it). The segmented controls now show their labels, "Fonte" and "Arrivo"; "Arrivo" stayed inline (an "Opzioni" popover would hide the mode the demo talks about). Counters are an even grid: 2 columns on phones, 3 on small screens, 6 from `lg`.
- **Colour: amber only for replay.** `--risk` (Media, at risk, link by hand) moved from amber to orange (`#ad3a0b` light, `#fb923c` dark); `--replay*` keeps amber. Alta is red, Bassa neutral.
- **Chips**: source tags ("Annunciato", "Previsto") are outline badges (Previsto dashed); the action is a filled secondary chip right after the PO code, the most important column. In the announced section the redundant "Annunciato" tag is not repeated on each row.
- **Contrast (WCAG AA 4.5:1)**, measured as the text token on its ground; pills on their 11% tint, blended per sRGB channel (the CSS mixes in oklab, within a few hundredths). Before → after, light theme: `muted-foreground` on `muted` 4.89 → 5.68 (`#6b6b6b` → `#616161`; on white 5.33 → 6.19); `late` on its tint 4.38 → 5.37 (`#d32222` → `#b91c1c`); `risk` on its tint 4.32 (amber) → 5.24 (orange); `ok` on its tint 4.33 → 4.88 (`#15803d` → `#15763a`); `idle` on its tint 4.62 → 5.32; `destructive` (Reject button) on its tint 4.07 → 5.37 (`#dc2626` → `#b91c1c`). Dark theme already passed: `muted-foreground` on `muted` 5.86, `late` on tint 5.76, `risk` on tint 6.85 (orange), `destructive` 5.76. The unit test `tokens-contrast.test.ts` now also checks every tone on its own tint and muted text on a hovered row.
- **axe in Playwright** (`@axe-core/playwright`, dev dependency; `e2e/a11y.spec.ts`): WCAG 2.0/2.1 A and AA rules on Today and the event detail, light and dark, must report no violation. It found two things beyond contrast: the row links and the search button had an `aria-label` different from their visible text (WCAG 2.5.3); the rows now carry the urgency and source as sr-only text inside the link, and the search button's name is its (sr-only on phones) text.
- **Touch targets**: segmented chips, chip menus, the IT/EN switch and the draft language switch are 32 px, 40 px tall on coarse pointers (inner buttons ≥ 36 px wide); action buttons use the default size (32 px) and 36 px on touch.
- **Phones (390 px)**: the sidebar rail is hidden below `md` (it took 52 px of 390); a menu button in the top bar opens the navigation in a left sheet (with theme and sign-out). Checked with the screenshot spec at 390 and an e2e test (no horizontal scroll, menu navigates).
- **Not done**: no "Opzioni" popover for Arrivo (see above); the counters keep showing the whole day's counts (not the filtered ones), so they still answer "how many today"; the urgency group header counts the rows shown, not the section total.

## prodlt without hindsight (3 Nov 2026, post-parity; merged 3 Nov after #10 closed, silver re-run pending)
- **Branch `fix/prodlt-hindsight`, waits for the parity report (#10).** Details, measured effect and silver re-run: `docs/post-parity/prodlt-hindsight.md`.
- **Question: which production orders may the BOM lead time (`prodlt`) read at an event's as_of?** Choice: the reference's on-time orders (`d_completed <= d_original + 7`) **completed on or before as_of**, per `(event_id, top item)`; none = the 14-day default. Why: `d_completed` and `d_plan_start` (launch) are final values; for an order completed by as_of both are past facts, so one condition removes both leaks and keeps the reference's statistic. "Released by as_of, planned dates only" was rejected: the export has no stable planned start and an open order cannot pass the on-time filter.
- Synthetic effect (65 events): 49 BOM `need_date`s on 20 events move (±1 day, or +7 where no on-time order was completed yet), 2 proposals change in announced mode, 3 in risk. Four eval cases change (`stock_unknown`, `bom_version`, `ask_partial`, `low_confidence_link`), listed in the doc. `test_evidence_replay` now shifts `d_completed` too.

## Other supply at its open qty (3 Nov 2026, post-parity; merged 3 Nov after #10 closed, silver re-run pending)
- **Branch `fix/open-qty-other-supply`, waits for the parity report (#10).** Details, sizing query and silver re-run: `docs/post-parity/open-qty.md`.
- **Question: how much does another open PO line supply at as_of?** Choice: `qty` minus the receipts known at as_of, by the ContractData rule (`qty_received` / `closed_flag` known once `d_received <= as_of`); a line received by as_of stays supply while short and not `S`, and drops out when full, over-received or closed. Why: under that rule every line of the reference's open set (`d_received` null or after as_of) has no known receipt, so changing only the `* 0` would be a no-op; the line the reference got wrong is the short, still-open one, which it dropped entirely.
- **Not changed (recorded):** a partial receipt before as_of whose last receipt is after it still counts the full qty (the contract has no per-receipt rows); lines closed without receipt (`S`, `d_received` null, likely cancelled) stay supply as in the reference; `ContractData.open_po_lines` (the `stock_and_supply` list) keeps the reference's open set.
- Synthetic effect: none (`PARITY` both modes, eval cases identical): the generator has no line short at an event's as_of. Generator gap added to the post-parity list.

## Small open items of #12 (2026-11-03)
- **Today group count.** Question: the urgency group header counted only the rows shown (the predicted section shows its first 10). Choice: the header gives the section's true total of that urgency, and the shown count when part is hidden: "Alta · 26 (10 mostrate)" / "High · 26 (10 shown)"; once "Mostra tutti" is open, or when nothing is hidden, "Alta · 26". A group with no row in the preview is not shown until the section is expanded (its rows are behind "Mostra tutti (N)"). Why: the header answers "how many High lines today" without opening the list. `groupByUrgency(shown, all)` + `groupHeader` in `lib/events.ts`.
- **Agent CSVs in the UI language.** Question: which agent CSVs are user-facing? Only `GET /suppliers.csv` (Suppliers screen). Choice: it now takes `lang` (`it` default, as the other exports) and is written by the exports' `to_csv`: UTF-8 BOM, CRLF, Italian headers with `;` and decimal comma, English with `,` and decimal point; file `kpi-fornitori-…` / `supplier-kpis-…`. The column set is unchanged (no names). Not changed: `evidence/` and `labels/` CSVs (offline analysis reports in long format, read by scripts and by silver, not downloaded from the UI): they stay English with `,`.
- **Supplier language: which table?** The contract has no suppliers table (supplier accounts live in `po_lines.supplier`, `item_master.ar_forn`). Choice: a small optional table `supplier_profile(supplier, language)` keyed by the 8-digit account, ISO 639-1 values `it/en/de/fr/es`, contract Part B7. As-of agnostic reference data, read by `ChainData.supplier_language` (also delegated by the predicted items' wrapper). Why a new table and not a column on `po_lines`: the language is a property of the supplier, not of a line, and silver can export it without touching the authoritative Part A tables.
- **Draft default language.** The supplier's language if `it` or `en`; English for another known language (we write to a German supplier in English, not in Italian); else (unknown) the UI language. The draft box shows "lingua fornitore: EN" ("non nota" when unknown). The draft text itself is unchanged.
- **Silver must export `supplier_profile`** (recorded, nothing asked): one row per supplier with a known language, as an optional view `supplier_profile` in the nightly export config. Source: a language/country field of the ERP supplier registry if there is one; else the most frequent language of the supplier's own emails (last 12 months, ≥ 3 emails). Until then the draft opens in the UI language, as before.
- **Synthetic package regenerated** with the new table: every other table is byte-identical in content (checked table by table), so no engine output changes.

## Role model v2 and planner scoping, behind settings (2026-11-03, #12)
- **Settings, env only:** `ROLE_MODEL=legacy|v2` (default legacy) and `PLANNER_SCOPING=off|on` (default off). With the defaults the app behaves as before (all existing e2e pass unchanged, except one message now role-neutral: "Your role can read this item but not decide").
- **One permission table** in `innova_agent/roles.py`: role → capabilities (`act_on_events`, `approve_drafts`, `reset_demo`, `export`, `manage_users`, `view_customers`). The agent sends the capabilities with the user (`/auth/verify`, `/auth/users/{id}`); the web checks capabilities, never role names, for actions (decision, draft use, follow-up approval, demo reset, exports, assignments). Routes stay a role table in the web (deny by default); sales is kept out of Follow-ups and Inbox (supplier mail), the rest is read-only for it. Why: one place decides what a role may do; the web cannot drift from the API.
- **Storage uses the v2 names.** Migration 0006 maps planner → buyer and controller → mrp_controller (adds `buyer`, `mrp_controller`, `sales` to `user_role`, outside the migration transaction as Postgres requires); downgrade maps back (sales → controller: read-only like sales) and rebuilds the 3-value enum, no user lost. `create_user` stores v2 names. `effective_role` names the stored role in the running model, so legacy reads buyer as planner. Why unconditional mapping and not one that depends on ROLE_MODEL at migration time: a migration whose effect depends on an env var is surprising; the setting only changes the vocabulary and permissions at the boundary.
- **Who acts:** buyer and mrp_controller act (decide, approve, reset), as the legacy planner; sales and the legacy controller read (export and customer impact only); admin all. mrp_controller, sales and admin see every supplier.
- **Scoping mapping.** Question: user → suppliers from where? Choice: the admin-managed `planner_assignment` table (existing, empty until filled), on a new admin page Settings → Supplier assignments (shadcn table + searchable multi-select). Two kinds, applied as a union: `supplier` (the 8-digit PO-line supplier account) and `buyer_code` (`item_master.ar_codappr`, the buyer code on the item, which the contract has: "probably the preferential material planner"; values 0, 128, 154, 145, …, where 0 on 58,589 items probably means unassigned — **to confirm with Innova**). Migration 0006 lets one supplier be assigned to several users (a buyer and a backup) and adds the `buyer_code` kind. No assignment = nothing in scope, and Today says so.
- **Where the scope applies:** as a filter over the cached day's run in the API (`scoping.scoped_run`, `api/events.run_for`), never inside the pipeline: `run_daily_triage`, its ranking, ids and outputs are identical with scoping on or off (test `test_the_pipeline_is_identical_with_scoping_on`). Every item endpoint goes through the scoped run, so an out-of-scope item is 404 (not 403: existence does not leak). Today's summary is recounted on the visible items. The decision export keeps the decisions on items visible in their own day's scoped run (predicted ids are per-day ranks). Demo cases are picked from the visible items (cache per scope).
- **Caller identity:** the web sends `X-User-Id` (from the signed Auth.js session) with the internal token, server-side. Without it the agent treats the caller as an internal tool (no capability check); with scoping on the scoped endpoints need it (401). The user is looked up only when scoping is on or a capability is checked, so read endpoints keep working without the database as before.
- **Not scoped yet (recorded):** the older read-model screens (Orders `/lines`, Suppliers, Customer deliveries, Follow-ups queue). They are parked until the chain works; `/lines?planner=` already filters by the same table.
- **e2e:** a second Playwright pass (`E2E_SCOPING=1`, part of `pnpm test:e2e`) starts the agent with `ROLE_MODEL=v2 PLANNER_SCOPING=on` and runs `e2e/scoping.spec.ts` only: the admin assigns a supplier in the UI, the buyer sees only it and another supplier's item is not found, sales cannot decide.

## Demo mode on real data, behind DEMO_REAL_DATA (2026-11-03, #12)
- **Setting, env only:** `DEMO_REAL_DATA=false` (default) keeps the 409 on a non-synthetic package; `true` (the silver Mac) lets the same demo run on a real package. No UI toggle. `DEMO_ANCHOR_DAY=YYYY-MM-DD` (optional) sets the first replay day; it must be inside the window (2025, cut at the export date and today), else the demo endpoints answer 409 with the reason; unset = the busiest 2025 day of announced emails, as before.
- **Same rules, nothing hard-coded:** the four roles (announced, predicted, High with customers late, accept) are picked by the existing `demo.pick_cases` rules, scanning the anchor first, then the busiest days (at most 10). A role with no match is returned in `missing` and the panel says "Nessun caso trovato nei giorni esaminati per: …" instead of failing.
- **Reset:** the same append-only marker row (no change to the audit trail); the decision log and the Today export hide decisions before the latest marker in demo mode, i.e. a synthetic package or `DEMO_REAL_DATA=true`. With the setting off again the marker hides nothing on a real package (tested).
- **Badge:** "Dati reali" / "Real data" in the top bar (from `/ui/meta.demo_real_data` on a non-synthetic store) and in the demo panel, instead of "Dati sintetici"; the panel note says real data, replayed, our estimates.
- **Privacy:** the case labels are fixed templates with counts; the only demo log line (`demo plan`) holds counts, the anchor date, event keys (`announced-22`) and the missing roles, never a name (tested).
- **Tested on this laptop** on a temp copy of the synthetic package with the manifest flag set to `"synthetic": false` (`tests/test_demo_real_data.py`): refusal with the default, cases with the setting, anchor from the setting and outside the window, reset and hide. Never on real data. How silver runs it: `docs/demo.md`.

## results/ stays in the repo (3 Nov 2026)

Question: `results/` (aggregates from the real export: supplier accounts, item codes; no names, text or prices) conflicts with the synthetic-only rule. Decision (Munir): keep it in the private repo as the agreed exception, no history rewrite. README and CONTRIBUTING label it; nothing else real may be added.

## Repo cleanup part B: unused v1 code (2026-11-03)

Question: which v1 code (the follow-up tracker of phases 1–4, 26–27 Oct) can go? Owner's rule: delete what is truly unused; move what is parked but planned to `legacy/` with a note; git history keeps everything; `results/` and `pipeline/export_results.py` stay. Usage was mapped with an `ast` import graph of `innova_agent` (with tests), vulture, knip on the web, and a grep of the routes the web calls.

| Candidate | Who uses it today | Decision |
|---|---|---|
| `engine/rules.py`, `guards.py`, `priority.py` (v1 trigger rules) | `readmodel/service.py`: line states, the Follow-ups preview, the `/counts` badges; `api/ui.rules_config` | keep (v1) |
| `engine/run.py`, `innova-agent replay`, `make replay` | writes `follow_up` rows for the Follow-ups queue; the e2e global setup runs it | keep (v1) |
| `engine/backtest.py`, `innova-agent backtest`, `make backtest` | nothing (it replayed the v1 triggers; the impact backtest runs on silver) | **delete**; its last report moves to `docs/archive/backtest-2025.md` |
| `importer/`, `innova-agent import`, `make import` | `run.py` fills `po_line_ref`, which `follow_up` references; `sources.py` is read by `readmodel/store.py`; e2e global setup | keep (v1) |
| `readmodel/` (incl. `supplier_stats.py`) | `api/ui.py` (Orders, Customers, Follow-ups, Inbox, Suppliers, Settings, search, line sheet, `/counts`, supplier-KPI CSV), `api/events.py` (DataStore), the v1 engine | keep (v1) |
| `queue.py`, `api/queue.py` | Follow-ups approve / edit / reject / undo (`e2e/approvals.spec.ts`) | keep (v1) |
| `drafting.py` | `tools/draft_supplier_email.py` (engine tool), readmodel, engine run | keep |
| `planners.py` | `api/access.py`, `api/admin.py` (scoping), `/lines?planner=`, `/planners` | keep |
| `worker.py`, `innova-agent worker`, compose `agent-worker` | nothing: it only ever ran a `noop` handler | **delete** |
| `jobs.py` | `/health` (last import) | keep, slimmed to `last_succeeded` (queue mechanics deleted with the worker) |
| `GET /today` (+ `ReadService.today`, `TodayResponse`/`Kpis`; web `api.today`, `getToday`, `Today` schema) | nothing: Today reads `/ui/events` | **delete** |
| Other `api/ui.py` routes (`/ui/meta`, `/counts`, `/lines`, `/lines/{key}`, `/emails/{id}`, `/followups`, `/inbox`, `/suppliers*`, `/planners`, `/customer-deliveries`, `/search`, `/settings/overview`) | web screens, sidebar badges, search | keep |
| Web `orders`, `orders/[key]`, `customers` | final screens 3 and 4 of CLAUDE.md | keep |
| Web `followups`, `inbox` | sidebar (with badges) | keep in place, documented as v1 / parked |
| Web `suppliers`, `suppliers/[account]` | sidebar; supplier-KPI CSV | keep in place, documented as parked (scorecard) |
| Web `settings`, `settings/assignments` | sidebar (admin); planner scoping | keep |
| Web `dev/ui` | not in the sidebar, hidden in production; asked for by `docs/ui-design-brief.md`; e2e | keep (dev tool) |
| Web `components/layout/coming-soon.tsx`; `components/ui/` avatar, scroll-area, select, separator, switch, tabs; `@fontsource/ibm-plex-*` | nothing (knip) | **delete** |

**Moved to `legacy/`: nothing.** Every parked screen (Follow-ups, Inbox, Suppliers, Settings) is still in the sidebar and shares `readmodel/` with final screens (Orders, Customers) and the `/counts` badges, so moving it would break navigation or the final screens. Following the brief, they stay in place and are documented as v1 in `docs/architecture.md`. No `legacy/` folder was created, since an empty one with only a README would add a place to look without holding anything.

## Customer margin with T2 (2026-11-03, #7, post-parity)
- **Question: how does the margin take the time terms?** Choice: T1 stays the engine rule (need = planned completion − 1 day, so the new completion already holds the arrival → production-end time); T2 (production completed → customer shipped) per product family of the produced item is subtracted from the slack: as-built `due − (new completion + T2)`, BOM `−delay_days − T2`. Why: silver's #7 finding; it is the proposal's formula without counting T1 twice. Details and numbers: `docs/post-parity/time-terms.md`.
- **Which item's family?** The produced item whose completion the margin reads: the link's own production order (`prod_item`) for as-built demand (the customer is linked to that order), the customer line's item for BOM demand. Why: that order ships to the customer, so its family sets the end → shipment time.
- **Setting `MARGIN_T2=median|p80|off`, default `median`.** `off`, no `time_terms` table, no family, or no row for it: T2 = 0, which is the reference slack exactly (parity mode, proven by a whole-package test and `impact-compare` = PARITY). `EngineConfig.margin_t2` defaults to `off` (the reference constants); `ContractData` and `impact-run` take the setting, so `docs/parity-kit.md` now runs with `--margin-t2 off`.
- **Rounding:** fractional terms round up to whole days (the cautious side: a smaller margin).
- **No T2 without a slack:** links with no customer slack (no customer, already shipped) carry `t2_days = 0`, `t2_source = 'none'`, so the invariant "slack recomputes from its parts" stays exact.
- **Only extra lateness counts, as before:** an unhit link (delay 0) with a negative margin is not counted late (the reference's `hit` rule); T2 can turn a hit link late, never an unhit one.
- **Replay and hindsight (accepted):** `time_terms` is an aggregate over the history, so a 2025 replay reads terms that include later shipments. Treated as a calibration constant, like the risk model's training; T2 is never per-order truth.
- **Contract:** optional table `time_terms(family, t2_median_days, t2_p80_days, n_links)` (B8, ≥ 0 checked) and the **optional column** `item_master.ar_famprod`: the contract had no family; the reader gained `optional_columns` (missing = read as all null) so packages without it still pass. Silver must export both.
- **Synthetic:** families HP / FC (2 / 8), AH (5 / 14), CH (11 / 32), KT without terms (fallback 0), assigned by code without the rng. Effect (median vs off, announced): 4 more events with a late customer (41 → 45), 4 proposals `chase` → `ask_partial`, 24 more late hit links; eval cases: 14 of 20 change (listed in the doc).

## Supplier reliability, one-line reason, email text (2026-11-03, #12)
- **Chip wording: "ritardi 28%" / "late 28%", not "affidabilità 72%".** Question: which of the two reads clearer on a Today row? Choice: the late share. Why: it is the number the tool measures (`supplier_history.late_share`, lines received > 7 days after the original date), the one the urgency rule reads (poor supplier at ≥ 50%) and the "Tasso di ritardo" of the supplier KPIs, so the row, the detail and the KPI screen say the same thing; a higher number is worse, which matches the other red/orange numbers of the row; "affidabilità 72%" sounds good while hiding that it only means "within 7 days", and planners would have to invert it to compare with the KPI screen. The chip turns orange at the same 50% threshold (`supplier_poor` from the API, so the web never re-implements the rule); no chip without history. The title gives the basis ("28% delle 25 righe ricevute…").
- **Supplier card on the detail:** late share, mean days late, p80 re-slip and lines received, as of the email date (the `supplier_history` output the `DayItem` already carries); "no line received before …" when there is no history.
- **One-line reason:** presentation text in `api/localize.py` (`reason_line`, `{it, en}`), never a change to the engine's machine `reason`. From the worst link: the most negative customer margin among hit links (ties: earliest need date), else the earliest hit need date; none when nothing is hit. It names the production order (or, for BOM demand, the customer line), the need date, the last announced arrival and the customer margin **including T2** (with "spedizione N gg inclusa" when T2 > 0). Shown as the first line under the proposal on the Today row and in the detail's proposal card.
- **Email text:** optional table `email_bodies(email_id, body)` (contract B9) and setting `SHOW_EMAIL_TEXT=false` by default. Only `GET /ui/events/{key}/email-text` returns it (404 when off, predicted, or missing); the web asks only when `events-meta.show_email_text` is true and shows a collapsed native `<details>` card ("Testo dell'email"), so there is no extra client JS. Never logged, never in the cards, detail, links or exports (tested, including the CSV/PDF exports and every log record). Synthetic package: one short fake Italian text per email; silver may export the real text only for the on-prem or demo run.

## Machine profiles and the real-data lock (2026-11-03)
- **Question: how does one repo run on real data on the silver Mac and on synthetic data on the laptop, without the laptop ever loading real data by accident?** Choice: a `MACHINE=laptop|silver` setting in the git-ignored `.env`; **unset means `laptop`**, the safe side. On `laptop`, every opening point refuses data not marked synthetic (`innova_agent/machine.py`, `MachineLockError`). Why: one switch, checked where data is opened rather than where it is used, so a new code path cannot skip it.
- **The marker.** Contract package: `contract/MANIFEST.json` `"synthetic": true` (already in the contract). v1 analytics store: the sidecar `MANIFEST.json` next to `innova_analytics.duckdb`, already written by `seed-synthetic`; **a missing marker counts as real**. Labelling sheets (label-score) carry no marker of their own, so on a laptop the folder needs a `MANIFEST.json` with `"synthetic": true` (the test fixtures write one). The decision reads only the manifest; no table is opened before it, and the message names the path and the fix, never a value.
- **Opening points locked:** `contract.reader.check_package` (hence `open_contract`, `ContractData`, `open_data`, impact-run, eval-cases, evidence, contract-check, the events API), `readmodel.store.DataStore` (the v1 API and replay), `importer.run`, the nightly runner (its export's `synthetic` flag, or the `current` package it scores; also inside `run_export` and `run_score`), `bench.run_bench`, `label-score`. The API maps the lock to 503 with the message; the CLI exits 2.
- **The real-data gate tests** (`test_gate1/4_real_data.py`) now run only on `MACHINE=silver`: on a laptop they skip even if a real folder is present.
- **`make env PROFILE=silver DATA_DIR=…`** refuses a missing DATA_DIR or one inside the repo (also through symlinks), writes `MACHINE=silver` and `DEMO_REAL_DATA=true`, and leaves `LLM_PROVIDER=fake` with a comment (ollama only when the GPU is free). An existing `.env` is never overwritten: the lines to change are printed.
- **`impact-compare` is not locked:** it reads two impact outputs (folders or a DuckDB file), which carry no synthetic marker; on a laptop they are our own synthetic runs.

## 2026-11-04 — Repo restructure, 4 Nov
- **Question.** The team and the assessors find the repo a black box: too many docs, files and leftovers, and nothing links the code to the supply-chain process.
- **Choice.** All the code, queries and config that run now sit in `system/`: `system/agent` (was `services/agent`), `system/web` (was `apps/web`), `system/infra`, `system/config`, `system/evals`, and `system/silver` (was the root `pipeline/`, renamed because it runs only on the silver Mac and `pipeline` clashes with `innova_agent/pipeline`). The rest is kept in `previous-materials/` (README there), never built, linted or tested. Excluding it needs no tool config: every tool (ruff, mypy, pytest, tsc, ESLint, Vitest, Playwright, the Docker build contexts) runs inside `system/agent` or `system/web`, and there is no pnpm workspace at the root.
- **Retired screens (owner confirmed).** Inbox, Follow-ups (queue and preview screen), Suppliers + supplier page, `/dev/ui`, the sidebar badges. Removed with them: `/followups`, `/inbox`, `/suppliers*`, `/counts`, `/queue*`, the `replay` CLI command and `make replay`, `queue.py`, `engine/run.py`, `readmodel/supplier_stats.py`, the supplier-KPI export and the `.eml` outbox setting (only the queue used it). Code and tests moved to `previous-materials/v1-follow-up-tracker/` in their tree. Orders at risk now builds its supplier filter chips from the lines instead of `/suppliers`; the command palette sends a supplier to Orders at risk filtered by it.
- **Kept although v1 origin (still used).** `readmodel/` (Orders, Customers, Settings, search, the line detail with its follow-up preview), `engine/rules.py`, `guards.py`, `priority.py` (thresholds, preview, line priority), `importer/` (`make import`; `/health` and Settings show the last import; `sources.py` is read by `readmodel/store.py`), `drafting.py` (`check_rephrase` is used by the supplier draft tool; `compose` stays as its tested v1 caller).
- **Docs.** Four entry points: `README.md`, `docs/how-it-works.md` (next PR), `docs/repo-map.md`, `CONTRIBUTING.md`. Every other living doc moved to `docs/reference/`; `docs/archive/` → `previous-materials/docs-archive/`. `DESIGN.md` / `PRODUCT.md` retired to `previous-materials/design-tooling/`, their still-true UI rules folded into `CONTRIBUTING.md`. `.impeccable/` retired; `.claude/skills/` removed from git (git-ignored, stays on disk). The real-data gate tests (always skipped on a laptop; gate 4 checked the retired scorecard) retired to `previous-materials/real-data-gates/`.
- **Alembic migrations stay** (the DB history must remain), including the follow-up tables nobody writes any more.
- **Web image fix found while checking `make dev`.** The web Docker build failed type-checking `playwright.config.ts`, which imports `e2e/lang` while `.dockerignore` leaves `e2e/` out (since the IT/EN commit of #12, before this restructure). `playwright.config.ts` is now in `system/web/.dockerignore` too: the image never runs Playwright.

## 2026-11-04 — archive/ replaces previous-materials/ (owner plan, option 2)
- **Context.** #34 (the `system/` layout) is in main. The owner keeps that layout and wants the retired material in `archive/` with the per-file table of #35.
- **Choice.** `previous-materials/` becomes `archive/`: `archive/parked/` (the retired v1 screens and code under their `system/` paths, the full pre-trim copies of the trimmed files, the real-data gate tests) and `archive/docs/` (superseded docs and screenshots, `DESIGN.md`, `PRODUCT.md`, `impeccable/`). Also archived, as the owner decided on the UNSURE items: `phase0-plan.md`, `ui-design-brief.md`, `ui-guide/` and the two manual web scripts (Lighthouse, real-data screenshots). There is no `archive/code/`: no file was dead (import graph, coverage, vulture, knip).
- **Kept current:** `spec.md`; the importer; `engine/` rules, guards and priority with `readmodel/followups.py` (Orders line-detail follow-up preview, Settings, `/health`, e2e).
- `archive/README.md` lists every file: old file, what it was, why archived, what replaced it, date. CONTRIBUTING has the "Current vs archive" rule: new work never imports from `archive/`.
- **Exclusion** stays by construction: every tool and both Docker build contexts run inside `system/agent` or `system/web`.

## 2026-11-04 — Step pages, file index, system map, follow-one-email (owner plan, PR b)
- **Question.** How to show, without drift, how every used file connects to the business process.
- **Choice.** Nine pages `steps/01..09/README.md` with the same eight headings. Each step's `walkthrough.yaml` lists, in execution order, what happens, the function, its test and the silver script (`analysis/silver_pipeline/`, pending). `make step-docs` (`system/agent/scripts/step_docs.py`) resolves every symbol to its current lines (Python `ast`; TypeScript regex plus brace matching) and writes the walkthrough tables, section 3 "Files" of each page, `docs/file-index.md` and `docs/system-map.md`.
- **File index.** `docs/file-index.yaml` gives every tracked file outside `archive/` exactly one home: a step, app shell, shared plumbing, run and deploy, or docs and results. Glob rules must not overlap; per-file overrides win. Tests sit next to the file they test. Python modules get an "imported by / entry point" cell from the import graph (CLI, API app, Alembic): the evidence that each one is connected. It replaces the hand-written repo map (`archive/docs/repo-map.md`).
- **Checks.** `make step-docs-check` is part of `make test`, and of a GitHub Actions job that runs without Docker (`.github/workflows/docs-check.yml`). It fails on a missing symbol or file, a file with no home or two homes, a module under `src/` that no entry point reaches, or a stale generated block. pytest also covers it (`test_step_docs.py`, `test_trace_doc.py`).
- **Follow one email.** `make trace` runs the real code on the synthetic fan-out email and writes `docs/follow-one-email.md`: email → extraction (fake provider plus the real schema check and cleaning) → delay_events → PO line and delay → supply → allocation → impact_links → impact_events → the API JSON → screens. `make trace EVENT=<key>` prints any package's event to stdout only, never to a file, so it is safe on silver.
- `scripts/` is now linted and type-checked.

## 2026-11-04 — README status from silver-latest (owner plan, PR c)
- **Choice.** `docs/status/silver-latest.md` holds one row per step (status done / partial / blocked, key number, last updated) plus per-step detail bullets, from the silver facts of 4 Nov (numbers register, coming from silver). `make step-docs` renders it as the status table of the one-page README and as section 6 of every step page; `make step-docs-check` (in `make test` and the docs-check workflow) fails when they disagree.
- **Status calls.** 01 partial (mail from .mbox / maildir files only), 02 partial (extraction on silver; the package's delay_events still from silver's script), 05 partial (stock not yet in the engine), 09 partial (urgency thresholds a draft); the rest done.
- The README is one page: what the tool does, the nine steps with silver (real data, never in git) vs laptop (synthetic), the status table, three run commands and a five-line repo map (steps/, docs/, analysis/, system/, archive/).

## 2026-11-04 — Ten steps, one numbering (owner plan, PR d)
- **Question.** The team knows the 10-box diagram "The agent proposes, the planner decides"; the repo had 9 step pages, so two numberings lived side by side.
- **Choice.** `steps/` follows the diagram exactly: `01-email-in`, `02-delay-event`, `03-po-line`, `04-new-date`, `05-stock-and-other-supply`, `06-production-orders`, `07-customer-orders`, `08-supplier-score`, `09-proposal`, `10-planner-decides` (`git mv`). The old 08 (risk model) becomes the supplier score, with the risk model as the "kept up to date in parallel" part; the old 09 splits into the engine proposal (09) and the planner's screens, decision, audit, assistant and exports (10).
- Each page keeps the eight sections and gains a short "Differences from the diagram" note under section 1 (for example: on the laptop the LLM is the fake provider; the engine runs with stock = 0; the margin uses `d_original` and T2; the tool never sends the email).
- `steps/README.md` draws the diagram (three groups, ten boxes linking to their folders) and a generated table: box → what the code does → main file → status, from each walkthrough's `summary` / `main` and `docs/status/silver-latest.md` (now ten rows). File-index homes, the README diagram and status table, the system map, the follow-one-email hop labels, the docs index and CONTRIBUTING all use the ten boxes.


## 2026-11-05 — The pipeline code lives in steps/ (owner plan, PR e)
- **Question.** Each step folder should hold its page *and* its actual scripts, SQL and tests, following the 10-box diagram, without splitting any file and without touching the app.
- **Choice.** Whole files move with `git mv` from `innova_agent` (packages `nightly`, `reference`, `pipeline`, `contract`, `data`) into `steps/`, now importable: `steps/s01_email_in` … `steps/s10_planner_decides` and `steps/shared/{nightly,contract,data,engine}`. Each file goes to the box of its main job; files several boxes use go to `steps/shared/`. `impact.py` (per-event loop: arrival, allocation vs baseline, completions, slack, proposal) goes with `allocate.py` to step 5, the allocation core; `links.py` (demands, plus events and other supply) to step 6. Boxes 4 and 10 hold only their page: their code is in `impact.py` (shared functions) and in the app. No logic change: `make impact-run` on the synthetic package gives byte-identical parquet files and report before and after (SHA-256 recorded in the PR).
- **Comments only.** Every moved file starts with `# Step N · <box>: what it does; input -> output; called by`. The functions of multi-box files (`impact.py`, `links.py`, `shared/data/contract_data.py`, `shared/engine/run.py`) carry `# Step N · <box>:` above them; `steps/shared/README.md` lists, from those tags, which box uses which function.
- **Packaging.** The project stays one editable install (`uv sync`). `dev-mode-dirs = ["src", "../.."]` makes its `.pth` put `src/` and the repo root on the path, so `steps` imports everywhere (dev, pytest, mypy, Docker) without copying it into site-packages and without symlinks. The agent image now builds from the repo root (`system/agent/Dockerfile`, compose `context: ../../..`, a Dockerfile-specific `.dockerignore` sending only `system/agent` and `steps`) and keeps the repo layout. `steps/ruff.toml` extends the agent's lint config; `make lint` checks and type-checks `steps/`; pytest covers `--cov=steps`. Non-editable wheels would not contain `steps` (none are built).
- **Tests stay in `system/agent/tests`** (grouped by step through `docs/file-index.yaml`, and listed on each step page): moving them would need a second pytest rootdir and duplicated conftest/helpers; one testpath keeps the config simple.
- **Step pages.** Sections: What this step does, Differences from the diagram, Inputs, Outputs, Scripts, SQL used, Shared code used, How to run, Tests, Status, Code walkthrough, Known limits and next. `make step-docs` (`scripts/step_pages.py`) generates the per-step diagram, inputs and outputs (from each walkthrough), scripts with function links, the SQL read with `ast` from the code's string constants (the SQL stays in the Python), shared code, tests, status and walkthrough; `steps/README.md` gets an overview diagram (3 groups, 10 boxes, each inputs -> scripts -> SQL tables -> outputs, with shared, the app and silver).
- **Entry points for silver.** No `python -m` entry point changed (`innova-agent …`, every `make` target and `python -m innova_agent.bench` are the same). Code importing the moved modules must use the new paths:

| Old module | New module |
|---|---|
| `innova_agent.nightly.mailbox` | `steps.s01_email_in.mailbox` |
| `innova_agent.nightly.extract` | `steps.s02_delay_event.extract` |
| `innova_agent.nightly.llm_v3` | `steps.s02_delay_event.llm_v3` |
| `innova_agent.nightly.clean` | `steps.s02_delay_event.clean` |
| `innova_agent.nightly.store` | `steps.s02_delay_event.store` |
| `innova_agent.nightly.link` | `steps.s03_po_line.link` |
| `innova_agent.pipeline.triage` | `steps.s03_po_line.triage` |
| `innova_agent.reference.impact` | `steps.s05_stock_and_other_supply.impact` |
| `innova_agent.reference.allocate` | `steps.s05_stock_and_other_supply.allocate` |
| `innova_agent.reference.links` | `steps.s06_production_orders.links` |
| `innova_agent.reference.margin` | `steps.s07_customer_orders.margin` |
| `innova_agent.nightly.features` | `steps.s08_supplier_score.features` |
| `innova_agent.nightly.score` | `steps.s08_supplier_score.score` |
| `innova_agent.pipeline.predicted` | `steps.s08_supplier_score.predicted` |
| `innova_agent.pipeline.pseudo_data` | `steps.s08_supplier_score.pseudo_data` |
| `innova_agent.pipeline.run` | `steps.s09_proposal.run` |
| `innova_agent.pipeline.chain` | `steps.s09_proposal.chain` |
| `innova_agent.pipeline.calls` | `steps.s09_proposal.calls` |
| `innova_agent.pipeline.options` | `steps.s09_proposal.options` |
| `innova_agent.pipeline.models` | `steps.s09_proposal.models` |
| `innova_agent.pipeline.cases` | `steps.s09_proposal.cases` |
| `innova_agent.pipeline.case_runner` | `steps.s09_proposal.case_runner` |
| `innova_agent.pipeline.case_copies` | `steps.s09_proposal.case_copies` |
| `innova_agent.nightly.runner` | `steps.shared.nightly.runner` |
| `innova_agent.nightly.cli` | `steps.shared.nightly.cli` |
| `innova_agent.nightly.config` | `steps.shared.nightly.config` |
| `innova_agent.nightly.export` | `steps.shared.nightly.export` |
| `innova_agent.nightly.sqlguard` | `steps.shared.nightly.sqlguard` |
| `innova_agent.nightly.package` | `steps.shared.nightly.package` |
| `innova_agent.contract.schema` | `steps.shared.contract.schema` |
| `innova_agent.contract.reader` | `steps.shared.contract.reader` |
| `innova_agent.contract.export_schema` | `steps.shared.contract.export_schema` |
| `innova_agent.data.base` | `steps.shared.data.base` |
| `innova_agent.data.contract_data` | `steps.shared.data.contract_data` |
| `innova_agent.data.lookup` | `steps.shared.data.lookup` |
| `innova_agent.reference.run` | `steps.shared.engine.run` |
| `innova_agent.reference.invariants` | `steps.shared.engine.invariants` |
| `innova_agent.reference.compare` | `steps.shared.engine.compare` |
| `innova_agent.reference.schema` | `steps.shared.engine.schema` |

## 2026-11-05 — Setup guide (docs/setup.md)

- **One guide, verified.** `docs/setup.md` replaces nothing (the Docker README and the deploy doc stay) but is the single entry point; every command in it was run on a fresh clone with synthetic data only, live-data steps on synthetic stand-ins (a copy marked real, a DuckDB and a Postgres stand-in ERP with a SELECT-only login, a synthetic mbox, a tiny model card).
- **`make db-shell` is read-only by default** (`PGOPTIONS=-c default_transaction_read_only=on`); writing needs an explicit `docker compose exec postgres psql`. **`make data-shell`** opens DATA_DIR in an in-memory DuckDB (store attached READ_ONLY, one view per contract parquet, `allowed_directories` = DATA_DIR then `enable_external_access=false` and `lock_configuration`), and every statement goes through the nightly's `sqlguard.check_select`. Without the guard a `COPY … TO` into DATA_DIR was still possible. The machine lock runs before anything opens. Chosen over requiring the duckdb CLI, which teammates do not have.
- **Seeding never writes next to a contract package.** `make dev` seeded whenever `innova_analytics.duckdb` was missing; with `DATA_DIR=<output_root>/current` (only `contract/`) on silver, the synthetic store was written into the real folder before `write_contract` refused (reproduced on a stand-in). The writer guard now refuses a folder whose `contract/MANIFEST.json` is not synthetic, and `make dev` seeds only a folder holding neither store nor package.
- **Nightly output and the app.** The nightly wrote only `contract/`; `/ui/meta`, `/lines`, `/customer-deliveries` and `/search` read the analytics store and answered 503 without it (every web page 500). See "Nightly builds the app's analytics store" below.
- **`make test` without `.env` stops at once** (`need-env` before `test` and `db-up`), instead of running lint and then failing in compose.
- **`make eval-cases` path.** After the move to `system/`, it wrote a git-ignored `system/system/evals/delay_cases.jsonl`; fixed to the tracked `system/evals/delay_cases.jsonl` (same content).

## 2026-11-05 — Nightly builds the app's analytics store

**Question.** With `DATA_DIR = <output_root>/current` (contract only) every web page failed: the read model (`readmodel/store.py`: top bar, Orders at risk, Customer deliveries, search, line and email detail) reads `innova_analytics.duckdb` + `emails/` + `model/`, which silver exported by hand and the nightly never wrote.

**Choice: (a), a nightly step `analytics` that derives the store from the night's package** (`steps/shared/nightly/analytics.py`), after export / extract / score and before the check and the atomic switch, so `current` always holds both. Rejected: (b) the API building a cache from the package (a second writer, a cache dir to manage, a cold first request, and the read model would differ between the API and `make import`); rewriting the read model onto the contract (large, touches every v1 screen and its tests).

**How.** Deterministic SQL over the package only:
- `po_lines`, `production_orders`, `production_components`: the contract tables (same columns as silver's store).
- `prod_customer_chain`: as-built link `prod_to_customer` → `customer_lines`; `prod_due` = `d_original` (stable date); the end-state lateness columns are null (never read in replay anyway). Cyberplan pegging is not used here: the store was as-built in v1 too; the engine (Today) keeps its own link priority.
- Emails: one per `delay_events` email (first line), sent at noon of `sent_date`, direction from `sender_role`; the email ↔ PO line links are the delay-event lines with their `match_confidence`. **No subject, sender or body** in the derived store (the event detail still shows `email_bodies` behind `SHOW_EMAIL_TEXT`). Non-numeric email ids get 10^12 + rank.
- Predictions: the `tuned_train_only` `risk_scores` with `scored_on` = their Monday. `DataStore` now joins the latest score with `scored_on <= as_of` (silver's file has no `scored_on` and keeps its behaviour), so a later week's score never reaches an earlier replay.
- `MANIFEST.json` at the package root carries the package's `synthetic` and `export_date`: the machine lock refuses a store derived from a real package on a laptop, and `/ui/meta` ends at the night.
- The runner opens the store (`DataStore`) before switching `current`; a failure keeps yesterday's package.
- No supplier names or item descriptions (no contract table holds them): the screens show account and item codes.

**Reload.** Docker resolves the `current` symlink when the API container is created; a restart keeps the old package (tested). `make reload-data` (`docker compose up -d --force-recreate --no-deps --wait agent-api`) after each night; the guide's wrapper runs it.

## 2026-11-06 — Pipeline cleanup: each step folder holds its own code (CLEANUP_PLAN, branch `cleanup`)
- **Question.** After PR e, `s05/impact.py` and `s06/links.py` held most of steps 3–9, step 4 had no code, part of step 9 lived in the app's tools, and 15 files in `steps/` imported the app. CLEANUP_PLAN (5–6 Nov) lists the moves.
- **Choice.** Moves only, in three commits (groups A, A12+C1, B). Function bodies are unchanged (checked with an AST comparison against `main`); engine output on the synthetic package is identical in all four modes and the eval cases regenerate identical. The old modules are deleted, not left as re-exports: every importer in the repo uses the new path.
- **Dependency rule.** `system/` imports `steps/`; `steps/` does not import the app, except the real-data lock and one setting (below). Where moved code read the app's pydantic models (urgency, draft templates, predicted options, `build_provider`), it now reads them through small read-only `Protocol`s that the models already satisfy: same bodies, no new types in the app.
- **Deviations from the plan, and why.**
  - `_level1` (step 5) no longer sets `new_completion`; `impact_event` applies step 6's `set_new_completions` right after it, to the same rows. Otherwise step 5 would import step 6. The values are the same (each row's completion depends only on its own `d_plan_end` and `delay_days`).
  - `demand_order` / `DEMAND_ORDER` stay in step 5 (`shortage.py`), not step 6: they are the allocation order, tagged step 5, and `_level1` uses them.
  - `_po_head` goes to `s06/demand.py`, not `s03/events.py`: it is the production-order header, tagged step 6; `build_events` does not use it.
  - `_climb` goes to `s07/customer_links.py` as the plan says, though it keeps its step-6 tag: it reads the pegging and as-built links to decide whether to climb.
  - The plan's `system/agent/pipeline/` is `system/agent/src/innova_agent/pipeline/` (the app's package); likewise C1 → `innova_agent/evals/` and C2 → `innova_agent/nightly/`, so they stay installed, linted, typed and covered. `system/evals/` keeps the `.jsonl` data.
  - `PredictedLine` and `PREDICTED_EVENT_ID_BASE` move from the daily-run models into `s08/predicted.py`, and `open_qty` into `shared/data/base.py`, so step 8 does not import the app.
  - `order_code` and `fmt_num` move to `steps/shared/display.py`: the step-9 draft needs them and the app keeps using them.
  - The nightly `config.py` stays in `steps/shared/nightly/`: steps 1, 2 and 8 import their config models from it. Only the runner and the CLI move to the app.
  - The label CLI (`innova_agent/labels/cli.py`) stays in the app (it uses the machine lock); the scorer moves to `s02_delay_event/labels/`.
  - `draft_numbers_unknown` stays in the tool: it is the assistant's numbers check (`assistant.validate`).
- **Not done (open).**
  - B3 (`slip_for`, `arrival_parts`): they adapt the engine's types to the tools' context and models, so they are interface code and stay in `tools/_common.py`.
  - The machine lock (`machine.py`) and `contract_data`'s `get_settings().margin_t2`: moving them needs a design choice about where `MACHINE` is read (a second reader of `.env` would be a second source of truth for the real-data lock). Left as the only reverse imports: `shared/contract/reader.py`, `shared/data/contract_data.py`, `s01/export.py`, `s08/score.py`.
  - C3–C5 (synthetic generator, evidence, devtools to new top-level folders): they would need packaging and Docker changes, not just moves. C6 waits for silver's scripts.
  - The small cleanups (functions used only by tests, the second quantile copy, archiving the old follow-up engine) are not done.
- **Module map** (for code outside the repo, e.g. silver's parity kit):

| Old | New |
|---|---|
| `steps.s05_stock_and_other_supply.impact` (`Reslip`, `reslip`, `quantile_cont`, `arrival_shift`, `event_qty`, `delayed_arrivals`, `Arrival`, `History`) | `steps.s04_new_date.arrival` |
| `steps.s05_stock_and_other_supply.impact.impact_event` | `steps.pipeline.impact_event` |
| `steps.s05_stock_and_other_supply.impact` (`DEMAND_ORDER`, `demand_order`) | `steps.s05_stock_and_other_supply.shortage` |
| `steps.s05_stock_and_other_supply.impact` (reasons, `NO_HIT_URGENCY_DAYS`) | `steps.s09_proposal.proposal` |
| `steps.s06_production_orders.links.build_events` | `steps.s03_po_line.events` |
| `steps.s06_production_orders.links.build_links` | `steps.pipeline.build_links` |
| `steps.s06_production_orders.links` (`other_supply`, `OTHER_SUPPLY_COLUMNS`) | `steps.s05_stock_and_other_supply.supply` |
| `steps.s06_production_orders.links` (`link_checks`, `event_summary`) | `steps.shared.engine.checks` |
| `steps.s06_production_orders.links._prod_lead_time` | `steps.s06_production_orders.demand` |
| `steps.s09_proposal.{run,chain,calls,models,options}`, `steps.s03_po_line.triage` | `innova_agent.pipeline.*` |
| `steps.s09_proposal.{cases,case_runner,case_copies}` | `innova_agent.evals.*` |
| `steps.s08_supplier_score.pseudo_data` | `steps.shared.data.pseudo_data` |
| `steps.shared.nightly.{export,package,sqlguard}` | `steps.s01_email_in.*` |
| `steps.shared.nightly.{runner,cli}` | `innova_agent.nightly.*` |
| `innova_agent.llm.provider` | `steps.shared.llm.provider` |
| `innova_agent.labels.{read,metrics,score,report}` | `steps.s02_delay_event.labels.*` |
| `innova_agent.tools.propose_action.POOR_SUPPLIER_LATE_SHARE` | `steps.s09_proposal.urgency` |
| `innova_agent.tools._common.{order_code,open_qty}`, `innova_agent.assistant.text.fmt_num` | `steps.shared.display` (`order_code`, `fmt_num`), `steps.shared.data.base` (`open_qty`) |

No `innova-agent` command or `make` target changed.

## 2026-11-09 — Working days in the engine (post-parity, branch `feat/workdays-value`, part 1)
- **Calendar module in `steps/`.** `innova_agent/workdays.py` moved unchanged to `steps/shared/workdays.py` (the engine must not import the app); every importer now uses `steps.shared.workdays`.
- **Setting `WORKDAYS` (`off` | `on`, default `off`).** With `on`, the ship days of a `date_kind = ship` date are added as Italian working days (`add_working_days`) to each announced date (both parts of a split); the risk re-slip stays in calendar days (it is measured in calendar days). `off` = the reference exactly. `EngineConfig.workdays` (default `off`), set by the app from `WORKDAYS` (`contract_data`), and `impact-run --workdays`.
- **New columns, always filled, appended at the end** (after the T2 columns, so no existing column moves): `impact_links.delay_working_days` (planned completion -> new completion; BOM demand: need date -> need date + delay_days), `impact_links.slack_working_days` (from due − margin to the due date; null when the margin is null), `impact_events.max_delay_working_days` (largest link value). They count with `working_days_between` and do not depend on `WORKDAYS`.
- **Sign rule.** A span that is not 0 in calendar days counts at least 1 working day with the same sign. Question: a 1-day calendar delay or lateness that falls on a holiday or weekend counts 0 working days; should it read as "not late"? Choice: no, it stays ±1. Why: `hit`, `customer_lines_hit` and the proposal count lateness in calendar days; a working-day column must never contradict them.
- **Nothing reads the new columns:** proposal, urgency, priority and the counts still use the calendar values.
- **Check.** Synthetic run in all four modes (announced/risk × T2 off/median, `WORKDAYS=off`): every pre-existing column of `impact_links`, `impact_events`, `events` and `supply_demand_links` equal to the snapshot taken before the change; impact-compare PARITY. The synthetic package has a single ship-date event (on a Tuesday), so `WORKDAYS=on` gives the same arrivals there; the holiday cases are covered by `tests/test_working_days_engine.py`.

## 2026-11-09 — Value of the delay (post-parity, branch `feat/workdays-value`, part 2)
- **Input.** No new contract column: the engine reads `po_lines.line_value`, `po_lines.qty` and `customer_lines.line_value` (Part A). They travel on the engine's own tables, appended at the end: `events.po_line_value`, `events.po_line_qty`, `links.customer_line_value`, then `impact_links.customer_line_value`. The reference columns are unchanged.
- **`value_customers_late`** = sum of `line_value` over the DISTINCT customer lines `(a, n, r)` (the key `customer_lines_hit` already counts) with a negative margin on a hit link. Several links to the same line (two production orders, two levels) count it once.
- **`value_po_delayed`** = PO `line_value` × delayed qty (`qty_used`, else `po_qty`, as the engine's `event_qty`) / ordered qty (`po_lines.qty`).
- **Null, never 0.** Question: a late customer line without a `line_value`? Choice: `value_customers_late` is null (unknown) for the whole event, never a partial sum or 0. Why: a number that silently leaves out a line understates the exposure. No late line at all = 0 (nothing is exposed). `value_po_delayed` is null when the value or the ordered qty is missing or 0.
- **Currency.** About 2 % of the orders are in a foreign currency. The value is taken as exported, with no conversion: the contract carries no currency or rate. Revisit when silver exports the currency.
- **Nothing decides on it:** proposal, urgency and priority formulas unchanged. The value is shown, not ranked.
- **UI.** One line in the event detail summary, "Valore esposto al ritardo" / "Value exposed to the delay" (not "cost": it is the value of the customer lines at risk, not a loss), euro with two decimals and the UI language's separators (Italian 1.234,50 €); null = "—". `value_po_delayed` and the working-day fields are in the API (impact tool output, `GET /ui/events/{key}`) but not shown.
- **Check.** Synthetic run in the four modes: every pre-existing column of `impact_links`, `impact_events`, `events` and `supply_demand_links` equal to the snapshot taken before part 1; impact-compare PARITY. An independent recount of `value_customers_late` matches on every synthetic event.

## 2026-11-09 — Credit lines left out of the value at risk (branch `feat/workdays-value`)
- Question: Part A's `customer_lines.line_value` goes down to negative values (credit / return lines). Should a late credit line lower `value_customers_late`? Choice (Jacopo, after review): no. Only late customer lines with a **positive** `line_value` count; lines with `line_value` ≤ 0 are left out, never subtracted. Why: a credit or return line is not value at risk, and subtracting it would hide the exposure of the real orders. A late line with no value still makes the total null. `value_po_delayed` is unchanged (taken as exported).

## 2026-11-11 — Rebase of the cleanup and workdays/value work on PR #41
- Question: #41 adds the `analytics` step to the nightly runner (`steps/shared/nightly/runner.py`), which the cleanup moved to `innova_agent/nightly/runner.py`. Choice: the moved runner keeps the step as #41 wrote it (export -> extract -> score -> analytics, then the switch); `steps/shared/nightly/analytics.py` stays where #41 put it, next to the nightly config, since steps 1, 2 and 8 and the runner read from there. #41's `data_shell.py` now imports `sqlguard` from its new home, `steps/s01_email_in/sqlguard.py`. Why: keep #41's behaviour unchanged and only follow the moves.

## 2026-11-11 — Real data on this laptop
- **Decision (Munir, 11 Nov 2026).** This laptop now develops and runs on real Innova data. The data lives **only** in `~/InnovaData/`, outside the repo, read-only. Synthetic data stays only as small test fixtures for the tests and CI; GitHub Actions never sees real data. Supersedes "Two machines" (26 Oct: "this laptop builds the app on synthetic data only").
- **Why.** The engine, the nightly and the screens must be checked on the real package where they will run, without a round trip through the silver Mac for every check.
- **Hard rules kept:** never copy real data into the repo; never print rows, item / order / supplier / customer codes, names, email text or addresses in output, logs, tests, commits, issues or PRs (counts, column names and formats only); never send real data to an external service; `DATA_DIR` read-only; never write the ERP or Cyberplan; no email sending; `as_of` replay; deterministic decisions; `LLM_PROVIDER=fake`.
- **Machine lock: a new `MACHINE=local`**, not silver semantics. Silver opens any path; reusing it here would let a real package copied into the repo (or anywhere) open. `local` opens synthetic data anywhere and real (or unmarked) data only when its path, with symlinks followed, lies under `REAL_DATA_ROOT` (default `~/InnovaData`, env-configurable) and outside the repo (the folder holding `steps/` and `system/`). A symlink in the root that points elsewhere is refused. `laptop` is unchanged and stays the default, for tests and CI; every test now starts on `MACHINE=laptop` and `LLM_PROVIDER=fake` (conftest), whatever `.env` exports. In Docker, `REAL_DATA_ROOT=/data` (the read-only mount) and `make dev` runs `whereami` on the host first, so the host path is the one checked. `seed-synthetic` refuses to write under `REAL_DATA_ROOT`.
- **Profiles.** `profiles/local.example.yaml` (tracked, placeholders) → `profiles/local.yaml` (git-ignored): flat `KEY: value` (`MACHINE`, `REAL_DATA_ROOT`, `DATA_DIR`, `LLM_PROVIDER`, `NIGHTLY_CONFIG`), read by `system/agent/scripts/profile_env.py`. When it exists, `PROFILE` defaults to `local`, and only `make dev`, `make check` (whereami + contract-check), `make whereami`, `make contract-check` and `make nightly` apply it; tests, lint, seeds and impact runs never do (`make impact-run` writes into the repo's `var/`). The nightly's own paths (output root, mailbox, model card) stay in its private config (`NIGHTLY_CONFIG`) rather than being duplicated in the profile, because the nightly CLI reads them from there. `.env` stays a laptop `.env`.
- **Guard** (`system/agent/scripts/check_no_real_data.py`, stdlib, Python 3.9+): run by `.githooks/pre-commit` on the staged content (`make hooks` sets `core.hooksPath`) and by the CI job `real-data-guard` on every tracked file. Blocks data files (parquet, duckdb, csv, mbox, xlsx, ...) outside `tests/fixtures/` and the `results/*.csv|json` pack; `/Users/<name>` paths; 8-digit numbers; order codes `O|H|R` + year + 8 digits (optional ` /line`); email addresses; `FORNITORE_<digit>` / `CLIENTE_<digit>`. It prints file, line and rule, never the value.
- **Allow-list choice: values, not paths.** A path allow-list (say, all of `tests/` and the generators) would let a real code into a test unseen, and the synthetic accounts use the real format (`1901xxxx`), so no number range proves "synthetic". Instead each exception is provable from the value itself: emails pass only on reserved domains (RFC 2606 / 6761: `.example`, `.test`, `.invalid`, `.localhost`, `example.com|net|org`), which every current address already uses; `/Users/<you>`-style placeholders pass; `FORNITORE_xxxx` and code templates pass (only a digit after the underscore is real-shaped); calendar dates (`YYYYMMDD`) and one-repeated-digit formats pass; every other 8-digit number or order code must be listed in `system/agent/scripts/synthetic_codes.txt`, where adding an invented code is a visible, reviewed line. The only unscanned files are the registry itself, the two lockfiles (written by uv / pnpm) and the `results/` pack (team decision of 3 Nov, kept exactly as `.gitignore` has it). No inline marker: a marker would exempt a whole line or file, not one value. Main passed with 45 accounts and 9 order codes registered.
- **Cleanup the guard found on main:** four real supplier accounts and one real order code quoted as examples in `decisions.md` and `data-dictionary.md` were replaced by `1901xxxx`-style formats; an example `/Users/…` path in a docstring became `/srv/…`. Still open, for Munir: the intermediary account kept by the 29 Oct decision is real and stays registered; `results/supplier_scorecard.csv` and `results/supplier_item_leadtimes.csv` carry supplier accounts (and item codes) by the 3 Nov exception, which the guard leaves as is.
- **`.gitignore`:** adds `**/InnovaData/`, `**/innova-data/`, `**/contract_real*/`, `*.mbx`, `*.parquet.*`, `/profiles/*.yaml` except `*.example.yaml`; the CSV fixture exception now covers any `tests/fixtures/`. No tracked file becomes ignored (`git ls-files -ci --exclude-standard` is empty); `results/` unchanged.

## 2026-11-12 — PDF attachments in the nightly extraction (steps 01–02)
- **Question.** Supplier order confirmations put the confirmed date per line in the PDF; the body-only extraction missed those delays. How to read them? Details and numbers: `docs/reference/pdf-attachments-report.md`.
- **Choice: the PDF's text layer (PyMuPDF), not OCR.** 14,745 of 14,748 real PDFs have one; it is exact and ~18,000× faster than OCR. PDFs without usable text are marked `unreadable`.
- **The only filter is the number of pages** (`extract.pdf_max_pages`, default 60, above the largest relevant PDF, 56 pages). **No filter on document type, ERP links or a classifier:** those were tested, but their relevance label was rule-derived, so no drop could be shown to be safe.
- **Cleaning** never removes a line with an item code, a date, a quantity or a PO reference. Real mailbox: 0 item codes and 0 PO references lost.
- **Two passes over the mailbox in step 02:** first without PDFs to select the emails; then the PDFs of those emails and their thread context only.
- **Prompt v3pdf:** v3 schema unchanged; the email's PDFs follow the body; earlier thread messages show up to 2 PDFs as context.
- **The date / quantity check** searches the body and the email's own PDFs, never the context.
- **Dependency:** `pymupdf` (AGPL-3.0 or commercial; to confirm with Innova for an internal tool).
- **Test fix:** `tests/nightly_helpers.open_po_line` left a half-read result on duckdb's shared default connection. DuckDB 2.0 then refused later `duckdb.sql` calls, and 5 importer tests failed depending on test order. It now uses its own connection.

## 2026-11-14 — Review of #46 (PDF attachments): fixes
- **PDFs off by default.** `extract.read_pdfs: false` keeps prompt v3 (body only) as the nightly default. Switch to v3pdf only after the 200-email pilot is scored on the hand-labelled set (#4/#21), with the numbers in the PR. Why: no LLM run with PDFs has been made yet.
- **Context window.** Ollama cuts a prompt longer than `num_ctx` without an error, and silver's 6,144 was smaller than the worst v3pdf prompt. `extract.num_ctx` (default 16,384) is now sent; the budgets were cut so the worst prompt (~42k chars, ~14k tokens at 3 chars a token) fits with ~2k left for the answer: all PDFs 30k → 24k chars, a context PDF 3k → 1.5k. Every run row stores `prompt_chars`, Ollama's `prompt_tokens` and `ctx_full` (prompt + answer reached `num_ctx`). A cloud model (e.g. Haiku) is not an option under the on-prem rule without Innova's consent.
- **PyMuPDF pinned to 1.x** (`>=1.24.10,<2`): 2.0 pulls onnxruntime, networkx and its layout models (~190 MB) that the text layer does not use. Imported only when a PDF is read. The licence (AGPL-3.0 or commercial) is still open with Innova; the library sits behind `read_pdf` only, so `pypdf` (BSD) or `pdfminer.six` (MIT) can replace it after a comparison on the 40-PDF accuracy set (silver).
- **One date recogniser** (`steps/shared/dates.py`) for the PDF cleaning (step 01) and the date check (step 02): dd/mm/yyyy, ISO, month names (IT/EN/DE/FR), week numbers, relative dates. Before, the cleaning knew only dd/mm/yyyy and could drop "settimana 48 … e-mail", "KW 48 … Tel." or "2025-11-26, contact …@…". The earlier "0.33% of dates lost" counted only dates the old rule recognised: to re-measure on silver.
- **Forwarded PDFs are context.** A PDF inside an attached email (`message/rfc822`) is `origin=forwarded`: shown with "(in a forwarded email, context only)", never used to confirm a date or a quantity.
- **`explicit_pdf`.** A new date found only in the email's own PDFs is `explicit_pdf`, not `explicit` (a confirmation lists every line's dates, the old ones too). Still counted as confirmed; the pilot measures its precision apart.
- **Attachment budget.** The email's own PDFs come first, most relevant first (confirmation, DDT, delivery note, packing list before drawings, price lists, catalogues), and share the 24k chars max-min fairly: a long first PDF can no longer push the confirmation out.
- **Visibility.** Run counts `pdf_<status>` and `pdf_own` / `pdf_forwarded`; a PDF read error logs the exception class (never the file name); both mailbox passes log their time. `truncated` again means the body only; `pdf_truncated` is new.
- **Label-score** splits every section by the key's optional `prompt_version` column, so v3 and v3pdf numbers are read apart.
- **Assumptions, to confirm with Innova** (business questions 1–2 of the review; they stay in the prompt until answered):
  - (a) when the email body and its PDF give different dates, the body's date is the promise (the body is newer);
  - (b) dates on Innova's own purchase order sent back by the supplier are never a new date (they are what Innova asked for).
  - To check in the pilot: the labelled set must hold a few emails of each kind, to see whether the LLM follows both rules.

## 2026-11-14 — pdfplumber replaces PyMuPDF for the PDF text layer
- **Question.** PyMuPDF is AGPL-3.0 or paid. Is there a permissive library that reads supplier PDFs as well?
- **Choice: pdfplumber (MIT, on pdfminer.six).** It was the only one of nine candidates that matched PyMuPDF on every check:
  - all values found;
  - table rows kept on one line: 100% on 535 synthetic rows and on the local sample.
- **The others:**
  - pypdfium2, pdftext, pypdf and Tika keep 22–85% of the rows together, and as few as 37% on the local sample;
  - pdfminer.six keeps none;
  - pypdf in layout mode reaches 90%, but it failed on one PDF generator.
  - Numbers and method: `docs/reference/pdf-attachments-report.md` §8.
- **Why rows matter:** a row split across lines leaves the LLM to guess which date belongs to which item.
- **Cost:** about 3× slower (49 vs 16 ms a page on the laptop). Fine for a nightly run that reads only that day's emails.
- **Tests:** synthetic PDFs are now written by hand in `tests/nightly_helpers.make_pdf`, so no PDF-writing library is needed.
- **Open:**
  - confirm on silver's 40-PDF accuracy set;
  - re-run the cleaning numbers there.
  - This supersedes the PyMuPDF choice of 12 Nov and the 1.x pin above.

## 2026-11-16 — Live data and cloud LLMs (NDA signed)
- **Decision (owner, 16 Nov).** The NDA with Innova is signed and Innova has given permission to work on the live data, cloud LLMs included. The plan moves from synthetic data to live data: the demo and the nightly run on Innova's data.
- **Where the data lives.** In local files on the machines covered by the NDA, under `DATA_DIR`: the contract package (parquet), the DuckDB files (analytics, extraction store, LLM readings) and the mailbox file. The software reads only these local files, read-only; no run-time fetch from a shared drive or remote database, no hard-coded data paths.
- **Git stays clean.** Real files never go into any repo (this one, its tests, fixtures, docs, logs and commits, and the prototypes). Tests keep generated fixtures; docs keep aggregates only.
- **Cloud LLMs.** Anthropic Claude (Haiku) and Google Gemini may be used for extraction, analysis and drafting, through the provider interface only, behind a guard that requires the consent setting (the NDA reference). The key stays in `.env`; logs keep counts and hashes only.
- **Unchanged.** Deterministic code still decides links, impact, proposals and priority; no email is sent without a planner's approval; the audit log is append-only; MRP dates are never changed.
- Why: the project's deadline needs the app working on Innova's own data, and the NDA now covers it. CLAUDE.md (Machines and data, Hard rules) was updated to match.
- **Replaces part of 11 Nov** (real-data safeguards, #43): the `MACHINE=local` lock, the profile and the real-data guard stay; "real data only in `~/InnovaData/`" becomes "under `REAL_DATA_ROOT`" (default unchanged), and "no cloud APIs" becomes "the approved cloud LLMs through the provider interface, after the consent guard (#52)".

## 2026-11-16 — The app's email pipeline replaces silver's scripts (plan: `plan-app-email-pipeline.md`)
- **Goal.** Email → LLM reading → PO-line link → delay event runs as code in the nightly, on live data. No hand-run research scripts, no hard-coded lists. Silver's scripts (`link_emails.py`, `relink_emails.py`, `build_delay_events.py`) are the reference to port and to compare against, then retire.
- **Link every extracted line, not only "delays".**
  - Question: link only the lines the LLM labels as delays?
  - Choice: no. Every line with a date is linked; whether it is late is decided by dates after linking.
  - Why: on the real package, 111 of 206 order confirmations and 113 of 216 shipping notices carry a date later than the original promise. They are real delays that the supplier does not call one. Lateness needs the PO line's `d_original`, which only the link gives.
- **Solicitations are never delay events.** Question: a `solicitation` line ("someone asks for a date") with a date? Choice: excluded from `delay_events` (config `exclude_event_types`, default `[solicitation]`). Why: it is a question, not a promise; its date is the date asked for. On the real package this removes 23 of 816 events.
- **Planner groups come from code, not from the LLM.**
  - Question: replace the 7 LLM event types with 3 labels ("delay / confirmation / other")?
  - Choice: no. Keep the 7 types for extraction, labelling and debugging, and derive 3 groups for planners:
    - **Late**: new date later than the original promise → action cards;
    - **Confirmed**: on time or earlier → info list;
    - **Open question**: solicitation → waiting.
  - Why: the document type and the lateness are different questions (a confirmation can be late). The labelled set (#4/#21) uses the 7 types.
- **Sender's supplier ranks the PO candidates.**
  - The mailbox reader keeps a sender key: the email domain, or, for the anonymised export, the code captured by a configured pattern. The address is never stored.
  - "Sender → supplier account" is learned from history: emails linked without using the supplier (order number + date, unique order hits), only before the email's date.
  - Forwarders and intermediaries are detected from data: a sender whose order-linked emails spread over many supplier accounts. Config overrides exist for both maps.
  - The sender's supplier ranks the item's open PO lines first; it never filters them.
  - Why: 12 % of the items (22 % of the real events) are bought from 2+ suppliers. Silver's scripts already use the sender (tag = last 4 digits of the account on 621 of 815 events). Silver's forwarder list is typed into the SQL; a list in code breaks on new data.
- **No hard-coded values.** Windows, tolerances, thresholds, the sender pattern, own domains and overrides are typed config (`extract.linking`, `extract.sender`), with defaults equal to silver's measured values. The PO year range comes from the package, not from a literal.
- **Strict replay, not silver's hindsight.** Silver's scripts read four things not known at the email date:
  - the tag → account map from all `po_lines`;
  - the supplier-code map from all readings;
  - thread links to later emails;
  - the PO window end from `d_due` (a final value).

  The app uses only data known by the email date (replay rule). A `silver` mode exists in the replay only to measure the difference.
- **Linking is recomputed every night** from the stored readings (the store stays insert-only for readings). Why: the learned maps improve as history grows, and a reading never has to be re-run through the LLM to benefit.
- **Contract values (owner, 16 Nov).** The app maps to Part A's values and does not extend the contract:
  - a `sender_role` outside the 3 allowed becomes `unknown`;
  - `selection_reason` = `nightly_all`;
  - the original value stays in the extraction store.
- **Silver's v1 `supplier_item_open` links (owner, 16 Nov).** No script on disk produces them. They are accepted as not reproduced, and the replay reports them separately.
- **Switch criterion (owner, 16 Nov).** Everything is built with `delay_events.source: export` (silver's table). The threshold for `store` is set per link method after the first replay on live data.
- **Stable event key (owner, 16 Nov).** Question: `event_id` is a row number, so a nightly re-link can shift ids and detach planner decisions in the audit log. Choice: a stable key, email + line (+ PO line for order-level events), before the switch. Why: a decision must stay attached to the same event across nights.
- **Validation without an LLM run.** `innova-agent link-replay` feeds silver's saved v3 readings (`email_llm_v3.duckdb`, run `v3c_2026-10-28`) through the app's linking and compares with the package's `delay_events` per link method, as an aggregates-only report. LLM re-runs are started by the owner.

## 2026-11-16 — S1: typed linking config (`steps/shared/nightly/config.py`)
- **New sections, all optional with defaults:**
  - `extract.linking`: windows, tolerances, order-event limits, `exclude_event_types`;
  - `extract.sender`: key `domain` | `pattern`, the optional anonymised-suffix prior, learned-map and forwarder thresholds, overrides;
  - top-level `delay_events.source` (`export` | `store`, default `export`).

  Existing config files stay valid. Defaults equal silver's measured values.
- **Dead settings are refused.** With `key: domain`, a `pattern` or `account_suffix_len` is an error, as is a pattern without exactly one capture group. Why: a typo or leftover must never silently disable a setting.
- **Contract mapping without extending Part A** (owner's choice, refined):
  - `selection_reason` is written null: the nightly reads every email, so there is no selection.
  - `sender_role` is set by code from the sender (own domain → `internal`, detected forwarder → `forwarder`, else `supplier`); the LLM's own guess stays in the extraction store.

  The contract check ignores nulls in enum columns (`contract/reader.py`), so no new values are needed.
- **Event types outside Part A are never written.**
  - Fact: v3 readings can carry `invoice_admin`, which Part A's `event_type` list does not have.
  - Choice: the delay-event builder drops lines whose type is not in Part A; `exclude_event_types` is checked against the LLM's v3 types.
  - Why: such a row would fail the package check, and an invoice is not a delivery promise.

## 2026-11-16 — S2: sender key (`steps/s01_email_in/sender.py`)
- **Key.** `key: domain` gives the lower-case domain. `key: pattern` gives the code the configured regex captures in the whole From header (the anonymised code sits in the display name), zero-padded to `account_suffix_len`. A miss falls back to the domain, and no address gives `""`.
- **Long codes are kept whole.** `zfill` only pads; a longer code is never cut. Matching to an account's last digits is step 3's job.
- **The address is never stored.** `MailMessage` gains `sender_key` and `in_reply_to` (the first id, in the same form as `thread_id`). The test checks that no field except body and subject holds the address; message ids carry `@` by the standard and are not the sender.
- **One domain helper.** `mailbox._domain` calls `sender.sender_domain`.

## 2026-11-16 — S3: rule links (`steps/s03_po_line/rules.py`)
- **Ported from silver's `relink_emails.py`, logic only.** The regexes are written fresh, and no real code or tag is copied.
  - `order_number_date`: number + order date within the tolerance; high.
  - `po_yy_format`: `YY/N` that is not a date, years from the package's `a` values; high with a unique order of the sender's accounts, else medium if unique.
  - `order_word_number`: order word + number, email year ±1; medium if unique, low if several.
  - One link per order; the strongest rule wins.
- **Not ported:**
  - v1 `supplier_item_open` (no source, owner's decision);
  - thread inheritance, which needs earlier emails and goes to S6;
  - silver's typed intermediary list, replaced by `is_forwarder` from the learned sender map (S4).
- **Window, strict mode.**
  - Question: when does an order fall out of the window?
  - Choice: a line received on or before the email ends on its receipt; a line still open at the email ends no earlier than the email (`max(d_original, sent)`).
  - Why: ending an open line on `d_original` drops exactly the most overdue lines, which are the ones a delay email is about. The first version did that and was fixed in review. Strict never reads `d_due` (a final value) nor a receipt after the email. `silver` mode reproduces `coalesce(d_received, d_due, d_original)` for the replay only.
- **Determinism.**
  - The order date is the earliest `d_order` of its lines (silver takes the first row, which depends on row order).
  - Ties are broken by `(a, s)`.
  - Lines with a non-numeric number are not quotable, so they are left out of `by_order`.
- **The text limit is config** (`rule_text_chars`, default 8000, silver's value).

## 2026-11-16 — S4: sender → supplier map (`steps/s03_po_line/sender_map.py`)
- **Evidence.** Only emails linked without using the supplier: the caller guarantees it (order number + date, unique order hits). Only evidence strictly before the asked date counts; the same day is excluded.
- **Learned map.** It needs at least `min_links` emails, and returns every account whose share reaches `min_share`. Several accounts can come back (ties, emails linked to two accounts), and the caller ranks them equally. An email counts once per account it is linked to, so shares can add up to more than 1.
- **Order of sources:**
  1. config overrides (no date, always win);
  2. the learned map;
  3. with thin history (fewer than `min_links`) and `account_suffix_len` set, the cold-start prior: accounts whose last N digits equal the code.

  Enough history with no dominant account gives nothing, not the prior.
- **Forwarders.** Linked emails spread over at least `forwarder_min_accounts` accounts, with no account above `forwarder_max_top_share`; or an override. `accounts_for` and `is_forwarder` are independent, and the linker combines them; with the defaults a detected forwarder never gets learned accounts anyway (top share ≤ 0.5 < 0.6).
- **Speed.** The evidence is kept sorted per sender and per account and queried with bisect: 50k synthetic emails took 0.03 s to add and 0.14 s to query.

## 2026-11-16 — S10: planner groups in the Today API (`steps/s03_po_line/groups.py`)
- **Rule.**
  - `solicitation` → `open_question`, even with a date (type trimmed, any case);
  - no announced date → `open_question` (nothing promised yet);
  - no `d_original` → `late` (lateness cannot be ruled out, so the event never drops off the action cards);
  - announced arrival later than `d_original` → `late`, else `confirmed`.
- **Which date: the announced arrival, not the raw `new_date`.**
  - Question: compare the email's `new_date` with the promise?
  - Choice: compare the arrival step 4 computes in `announced` mode: ship days added for a ship date, the last part of a split, no risk re-slip.
  - Why: a ship date on the promise day arrives 3 days late. The first version compared `new_date` and would have filed it as "confirmed"; this was caught in review. Without the re-slip, the group does not change with the arrival mode the planner picks. `pipeline/chain.py` computes it with `delayed_arrivals`.
- **Predicted events** go through the same rule and are always `late` by construction; `source=predicted` still tells them apart.
- **API.**
  - `DayItem.group` and `EventCard.group`;
  - `summary.by_group` (always all three keys), counted over the whole visible day before the `source` / `group` / `limit` filters, so tab counts stay put;
  - `GET /ui/events?group=all|late|confirmed|open_question`, default `all` (unchanged behaviour).

  The group is set where each `DayItem` is built (`chain.py`), since it is per event; triage works per email.
- **Out of scope:** the Today exports do not take `group` yet; the optional `open_questions` contract table is not built.

## 2026-11-16 — S5: linker completion (`steps/s03_po_line/link.py`)
- **Silver's six levels, same names and confidence:**
  1. `llm_order+rule_link`
  2. `llm_order`
  3. `rule_link` / `thread_link` / `supplier_item_qty`
  4. `supplier_item_unique|multi`
  5. `item_main_supplier_*`
  6. `item_any_supplier_*`

  A PO entered after the email gets +10 unless its order number matches. Ties break as silver: quantity hit, main supplier, gap to the old date, `d_original`, then `a, n, r`. High: levels 1–3 and `supplier_item_unique` (medium when the PO is after the email). Medium: `supplier_item_multi`, `item_*_unique`. Low otherwise.
- **The sender's supplier ranks, never filters:** a candidate from another supplier stays in the list, lower.
- **Supplier-code item map** (`SupplierCodeMap`).
  - Key: (supplier account, the supplier's own code) → our item, learned only from readings sent strictly before the email.
  - An answer is given only when the pair maps to exactly one item. Disagreeing evidence gives no fix; silver takes an arbitrary `min()`.
  - It is keyed by account, not silver's 4-digit tag. A mapped item must be in the catalogue.
- **`open_total`.** The quantity equals the open total of the supplier account's lines for the item, counting lines ordered by the email and not received before it. Silver uses the tag, and a receipt after the email.
- **`none:already_received`.** Any line of the item received in the `already_received_lookback_days` before the email, when none is open, as silver's `BETWEEN`.
- **Constants that stay in code:** the float-equality epsilon (0.01), the thousands-separator fix (×100 / ÷1000) and the 7-character minimum for catalogue fixes. They detect format errors and are not business tolerances; the windows and quantity tolerance are config.
- **Compatible by default.** All new inputs (`sender_accounts`, `rule_keys`, `thread_keys`, `sent`) are optional, so existing callers give the old answers. `extract.py` is wired in S8.
- **Check.** Engine impact-run on the synthetic package before and after: PARITY, 0 differences.

## 2026-11-16 — S6: the delay-event builder (`steps/s03_po_line/delay_events.py`)
- **One pure, chronological function** for the nightly and the replay, `build_delay_events`. Emails are walked by `(sent_at, email_id)`, and the result does not depend on input order (tested over shuffles). A repeated `email_id` is refused.
- **Per email:**
  1. the sender (forwarder flag, accounts);
  2. rule links;
  3. thread keys from strictly earlier emails of the thread or the parent's thread;
  4. per line, clean → item fix → candidates → quantity scope;
  5. order-level events;
  6. only then the learners take this email's evidence (sender map, supplier-code map, thread memory).
- **What teaches the sender map:**
  - supplier-independent links only: `order_number_date` rule links, and LLM order numbers that match exactly one order;
  - own-domain mail teaches nothing (it would make Innova look like a forwarder), but its links still feed thread memory;
  - a forwarder's evidence is kept, so it stays detected.
- **Thread memory** holds rule links plus inherited orders (silver's R5), not item-level picks. Inheritance applies only to an email with no rule links of its own. It is filtered to the sender's accounts when known.
- **Order-level events:**
  - only for lines with no item candidate at all, as silver;
  - `order_level_llm` needs the sender's accounts, so a forwarder or unknown sender can only get `order_level_rule`;
  - a medium order event is kept only when no line event of the email sits on the same PO line.
- **Contract fit:**
  - `selection_reason` null; `sender_role` from the sender;
  - `supplier_tag` = the anonymised code (pattern key, digits only), else null, so a domain is never written to the package;
  - solicitations and types outside Part A are dropped (counted);
  - v3 `quality` → Part A `quality_rework` (renamed in review; the first version sent it to `other`); any other unknown reason → `other`, counted.
- **One linking config.** `candidates()` reads the index's config and the fan-out reads the builder's, so the builder now refuses a mismatch (added in review).
- **`silver` mode** changes only the rule-link window. Silver's other hindsight (thread links to later emails, the code map and tag map from all data) is not reproduced in either mode.
- **Check.** Engine impact-run before and after on the synthetic package: PARITY (65 events, 0 differences). Deliberately broken versions fail the tests: thread `<=`, no learning, unsorted input.

## 2026-11-16 — S7: link-replay, and its first run on live data
- **Command.** `innova-agent link-replay` (`make link-replay`) feeds saved v3 readings and the mailbox export through `build_delay_events` and compares with the package's `delay_events`. There is no LLM. The report is aggregates only, never ids, codes, dates or text (tested). Choices:
  - only error-free readings of the run; the latest wins if an email was read twice;
  - every email builds an `EmailInput`, read or not, for the thread memory;
  - `In-Reply-To` is resolved to an email id;
  - a threadless email gets its own thread;
  - the machine lock applies to the package;
  - `--out` inside the package is refused;
  - a minimal yaml may hold only `extract.own_domains / linking / sender`.
- **The silver config lives outside git** (`Innova_Work/link_replay_2026-11-16/nightly.yaml`): Innova's own domains, `key: pattern` with the anonymised `FORNITORE_` code, `account_suffix_len: 4`.
- **First live run** (16 Nov, code `ba55b2e`, readings `v3c_2026-10-28`; 35,825 emails, 4,728 read, 5,630 lines; about 84 s per mode):
  - **Silver's 816 events:** 754 found under the same key, **716 on the same PO line (88 %)**, 38 on another PO line, 62 missing.
    - The largest missing groups are `order_level_rule` (30) and `rule_link` (22).
    - The `rule_link` count includes silver's v1 links, which are not reproducible.
    - 28 solicitations are excluded by design.
  - **On the joined rows:** `new_date` equal 754/754, `qty_used` 731/754, slip 718/754.
  - **Per method, same PO line:**
    - `llm_order` 33/33
    - `llm_order+rule_link` 139/142
    - `order_level_llm` 60/61
    - `supplier_item_qty` 39/40
    - `supplier_item_unique` 11/11
    - `supplier_item_multi` 35/37
    - `rule_link` 233/286
    - `order_level_rule` 132/162
    - `thread_link` 16/21
    - `item_main_supplier_unique` 17/22
  - **Strict vs silver mode:** the same per-method table (1,118 vs 1,113 events). Refusing silver's hindsight costs nothing measurable.
  - **Our extra events: 364**, mostly medium:
    - `supplier_item_multi` 80;
    - order-level 143;
    - `supplier_item_qty` 38;
    - `supplier_item_unique` 32.

    Why: the learned sender map covers more emails than silver's tag map (8,722 email lookups mapped). Whether they are right is for the labelled set (#4/#21), not for agreement with silver.
- **Switch status.** `delay_events.source` stays `export`. The owner sets the threshold per method from this table (decision of 16 Nov). The next evidence is to score the extra events and the 38 PO-line disagreements on the labelled set.

## 2026-11-16 — S7 link-replay: fair comparison and an ERP-receipt truth proxy
- **Fair comparison.** Silver's `delay_events` was built from part of the readings only, so "ours only" mixes real disagreements with emails silver never had. A new section repeats the comparison on our events restricted to the emails present in the reference file. The email set comes from that file; no selection names are coded. The full section stays. When `llm_v3_runs.selection_reason` exists, every app-only event is also counted per reason, on and off the reference emails.
- **Truth proxy.** For each event (ours and reference), the PO line's `d_received` from the package's `po_lines` (via `PackageIndex`). Per match_level x confidence: events, received, received late (more than 0 calendar days after `d_original`), and |`d_received` − `new_date`| in Italian working days (`steps/shared/workdays.py`, no supplier closures) in buckets ≤3, 4–10, 11–30, >30.
  - For the rows where ours and the reference sit on different PO lines, the report says which side's line was received closer to its own `new_date`: ours, reference, tie, or `no_receipt` when either side lacks a receipt.
  - `d_received` is hindsight. It is read only by this report, never by the linking.
  - It is a proxy: a line received on the announced date does not prove the email was about that line.
- **Privacy.** Still counts and category labels only, plus late shares as percentages. Tested with ids, codes and date strings.

## 2026-11-16 — S9 core: the nightly `events` step (`steps/s03_po_line/package_events.py`)
- **When it runs.** Only with `delay_events.source: store`, after `extract` and before `score` (score checks the package), on every night that builds a package. With `export` the runner adds no step and the package is the export's, byte for byte (tested).
- **Reader interface.** The builder's inputs come through `EventInputs.emails(as_of)` → `EmailInput` (metadata + reading). `InMemoryEventInputs` serves the tests. The store-backed reader is S8 (blocked by PR #46); it must also return a reading's lines in stored `line_no` order, since the builder numbers them 1..n.
- **No reader → the night fails.**
  - Question: write an empty `delay_events` until the reader exists?
  - Choice: no. `source: store` without a reader fails at `events`, the new folder is deleted and `current` stays.
  - Why: an empty table would look like "no delays today" to every planner.
- **Cut at `as_of`: sent on or before**, as extract's `after_as_of` filter, so the emails extract reads tonight are linked tonight. A reader that returns later mail is cut and counted (`emails_after_as_of`).
- **Export.** With `store`, `delay_events` needs no view and is not read even when configured (silver's rows never mix with ours). The export then skips its own contract check; the `events` step checks the whole package after writing.
- **Machine lock** is checked on the package before any table or reading is read.
- **Log:** nine counts, never ids, codes, dates or text. The builder's per-category counts stay out of the nightly log.
- **Not done here:** the manifest does not record which source wrote `delay_events`; `event_key` will be added to the contract after its PR merges.

## 2026-11-16 — Stable event key (`steps/shared/engine/keys.py`)
- **Question.** `event_id` is a row number over (sent date, email, line, PO line). One new event for an older email shifts every later id, and the audit log stored decisions under that id, so a nightly re-link could move a decision onto another event.
- **Choice (owner's rule).** `event_key` = `<email_id>|<line_no>` for a line-level event; `<email_id>|<line_no>|<a>|<s>|<n>|<r>` for an order-level one (codes `upper(trim())`). One pure function builds it, from the engine's `events` table up to the API.
  - `event_id` stays for display and parity. Part A is unchanged, so `impact-compare` still joins on `event_id`.
  - Predicted items get `risk:<Monday>|<rank>`, a rank like their id. Their decisions were already read per day.
- **Audit log.**
  - A new decision row has `entity_id = event_key`, and its details add `event_id` and `event_key`.
  - Reading matches the key **or** the bare id, so rows logged before today are still found. Nothing is rewritten or deleted, and no migration was needed.
  - The fallback has a known limit: an old row keyed by a bare id can still show on whatever event holds that id tonight. That is today's behaviour, and it only affects rows logged before the key existed.
- **Demo reset markers** now carry `keyed_by: "event_key"` and name cases by key. A marker without `keyed_by` (written before today) still matches by `event_id`.
- **Exports.** The decision log keeps its display column (`announced-<id>` of the night the decision was logged). It now lists rows of both kinds, where before it dropped any row that was not a bare id. The scope filter matches by key or by old id.
- **Uniqueness.** The key assumes one line-level event per (email, line). The builder guarantees this; silver's export is not checked. `report.md` counts "events sharing an event_key" (synthetic: 0). The count is reported, not raised, so a night with such rows still publishes. Owner to check the count on the first silver run.
- **Not done.** The route key (`announced-<event_id>`) is unchanged. A bookmarked URL can still point to another event after a re-link. No rule yet for an event that changes or disappears after a decision (note §6).
- **Check.** Synthetic `impact-run` before (base `c81158b`) and after: PARITY, 65 events, 0 differences.

## 2026-11-16 — Event key review: stored line numbers, decisions on a moved PO line
- **A. Line numbers.** The builder numbered a reading's lines 1..n by position; the export carries silver's stored `line_no`. A stored [1, 3, 4] gave other keys under `source: store` than under `export`.
  - Choice: `EmailInput.line_nos` (optional) carries the stored numbers; the builder uses them, else position. A count or repeat mismatch is refused (a wrong number would put a key on the wrong line).
  - The link replay passes them, so its renumbering step and the `events_line_no_renumbered` count are gone. The S8 store reader must pass them too (TODO in `package_events.py`).
- **B. A decision must not follow its line onto another PO line.** A line-level key (`email|line_no`) survives a re-link to another PO line, and the decision row named no PO line.
  - Choice: `log_decision` also stores the event's PO line in the audit details (`po_line: {a, s, n, r}`). Existing rows are not touched.
  - Reading: a keyed row whose stored PO line differs from the item's current one (codes `upper(trim())`) is not the item's decision. `GET .../decisions` returns it in a new `stale_items` list (additive; the detail page says "decided on another PO line"); the Today export does not count it as decided; the demo count skips it.
  - Rows without a stored PO line (before today) behave as before.
- **Accepted, not fixed: old bare-id rows.** Decisions logged before 16 Nov under a bare numeric id can still attach to whichever event holds that id tonight. Accepted because such rows exist only in demo / dev databases. Revisit before go-live: count real rows; if any, a rekey migration.
- **Check.** Synthetic `impact-run` vs main: PARITY.

## 2026-11-15 — Anthropic provider for the order confirmations (step 1 of 6)
- **Question.** The new order-confirmations feature reads supplier PDFs. CLAUDE.md says "no cloud services". Can we use Claude Haiku, with the API key Innova provided?
- **Choice.** Add the code of an Anthropic provider (`steps/shared/llm/anthropic.py`), **off by default**: `build_pdf_extractor` returns the fake reader unless it is asked for `anthropic` with a key. Authorised by the user for this feature only; the key was provided by Innova. The delay pipeline is unchanged (`provider.py`, `build_provider`, the Ollama/fake default).
- **Why / conditions.** The integration is written ahead of the data agreement requested from Innova. Until that agreement is signed: no real call, no real data, tests run without network with a recording client and a fake key. The key lives only in `.env` (git-ignored) and is never logged, printed, put in an exception or a repr.
- **Plain httpx, not the `anthropic` package.** One POST to `/v1/messages`, `anthropic-version: 2023-06-01`; PDFs as base64 `document` blocks (file name as `title`), then the text; the schema is enforced by one forced tool (`tool_choice` = that tool) whose input is the answer.
- **No `temperature: 0`.** The brief asked for it, but Claude Haiku 5.5 rejects any `temperature` other than the default 1 with a 400 (current API docs). It is not sent; the forced tool and its schema pin the output. With a forced tool, Haiku 5.5 answers with the tool call and no thinking.
- **Unusable answers are errors.** No `tool_use` block, `stop_reason` `refusal` (no server-side fallback on Haiku 5.5) or `max_tokens` (the tool input would be cut) raise `PdfExtractionError`; HTTP errors and timeouts propagate, as in `OllamaProvider`. Token counts are kept in `last_tokens` either way.
- **Docs tooling.** `make step-docs-check` fails on a module no entry point reaches. Until step 2 wires the reader into the app, `scripts/step_docs.py` lists it as its own entry point, "Order confirmations (not wired yet)"; `docs/file-index.yaml` gives the three new files a home. Remove that entry point when the app imports the module.

## 2026-11-15 — Order confirmations, step 2: reading and normalization
- **Values as text, conversion in code.** Haiku copies every value exactly as written (`steps/confirmations/schema.py`); `normalize.py` converts it with pure, table-tested functions. Each value keeps its original text and a flag (`ok`, `missing`, `ambiguous`, `unparsed`), so a wrong conversion can be traced and the model never "fixes" a number or a date.
- **Ambiguous numbers.** With both separators the last one is the decimal. One separator before exactly three digits ("1.234", "1,234") is `ambiguous` unless the document's own style settles it: the style comes from the document's unambiguous numbers (quantities, prices, discounts, amounts) and is used only when they all agree. A leading 0 ("0,500") and a repeated separator ("1.234.567") are never ambiguous. Compound discounts ("10+5") are `unparsed`. Week numbers ("sett. 48") are `unparsed` dates for now.
- **Order references.** `parse_order_ref` returns number, series (letters after "/", upper case) and a date only when exactly one full date is written. No ERP match here (step 3).
- **Units.** Upper case and trimmed; only PZ, PCS, NR, N., PEZZI become NR (the list asked for; other aliases wait for real examples).
- **PDF selection.** Only the email's own PDFs; no forwarded, too long or broken ones; drawings, price lists and catalogues (relevance 1) out; scans kept (Haiku reads the image); most relevant first, then message order; at most 3. Uses `attachments.py` as it is.
- **Neutral file names.** The PDFs go to the API as `attachment-N.pdf`: file names can carry supplier names. The user text holds only the email date.
- **Errors.** Wrong answers become a status (`invalid_json`, `schema_error`); extractor errors (`PdfExtractionError`, httpx) become `extractor_error` with the exception type only. Keys the model adds beyond the schema are dropped. Any other exception is a bug and propagates. An empty `documents` list is `ok` with nothing found.
- **No storage until step 3.** `read_confirmation` returns a Pydantic object and writes nothing.
- **Key safety in tests.** `tests/conftest.py` gets two autouse fixtures: `ANTHROPIC_API_KEY` is removed from the environment of every test (`make test` exports `.env`), and any httpx request (sync or async) to `api.anthropic.com` raises before it leaves. `test_anthropic_guard.py` proves both.
- **Docs tool.** The "Order confirmations (not wired yet)" entry point of `scripts/step_docs.py` now also lists `steps.confirmations.read`; `steps/confirmations/*` is homed with the shared pipeline code in `docs/file-index.yaml`.

## 2026-11-15 — Order confirmations, step 2b: fixes after the first real run (3 confirmations)
- **Swapped item codes are fixed in code.** On a layout with a supplier-code column and an Innova-code column the model swapped the two on every line. `is_innova_item` checks the Innova shape (`^(?:\d{4})?N\d{6}[A-Z](?:\d{3})?$`, trimmed, upper case). If `innova_item` lacks it and `supplier_item` has it, they are swapped back (`item_fix = "swapped"`); if neither has it, `item_fix = "no_innova_code"`; if `innova_item` has it, nothing changes (also when both look like Innova codes). The prompt now describes the code too, but the check in code is what we rely on.
- **Date kind from the label, in code.** The model left `date_kind` unknown even under "DataEvasPrev" and "Dt.Cons.". A table of words looked up in the lower-case label decides: ship = evas, sped, dispatch, ship, versand, partenza; delivery = cons, deliver, arriv, liefer, resa. One kind found → the label wins; none or both → the model's kind. Both the final kind and `date_kind_source` (label / model) are kept. Words are substrings, so the table may need care with new labels.
- **Two dates on a line** (confirmed / requested): the prompt and the schema descriptions now say where each goes. No code fix: which of two dates is the confirmed one cannot be told from the text alone.
- **Missing date seen in the evidence:** flagged `missing_but_in_evidence`, never filled (step 3 decides). The check uses the shared date recogniser, which also reads day.month pairs: a price like "12.10" can raise the flag. It is a signal only.
- **Type tolerance.** A JSON number in a text field becomes `str(value)` and its value is flagged `from_number`; it is always parsed with "." as decimal and it does not vote on the document's number style. Booleans are not converted. A `doc_type` or `date_kind` outside the enum becomes "other" / "unknown". Every such change is listed per line / document in `coerced`, which is not in the model's schema.
- **Schema errors are explained.** `error_fields` lists "path: error type" for each Pydantic error (e.g. `documents.0.lines.0.quantity_text: string_type`), built with `include_input=False`: never values or input text. The script prints them on stderr.
- **Order references with a year.** "2025/8036", "O 2025/8036", "8036/2025" give number 8036 and `year` 2025: next to "/", four digits from 2000 to 2099 are the year, one to three letters the series. Step 2 results are unchanged (year null).
- **Prompt conf-v2** with the rules above (Innova code shape, date label and kind, two dates, report every visible value).


## 2026-11-17 — Order confirmations, step 2c: Innova's order reference by label, stability check
- **The model reports, the code chooses.** On an Italian confirmation with several header references, Haiku once returned Innova's order (after "Vs. riferimento") and once a supplier code of the shape letters + digits. Prompt `conf-v3` asks for EVERY header reference with the label written next to it (`innova_order_refs` = list of `{text, label}`) and says not to choose. The answer in the conf-v2 shape (a list of strings or numbers) is still accepted, with `label` null.
- **Label table** (`normalize.py`, lower case). Customer (Innova's order): vs. rif, vs rif, vostro rif, vs. ordine, vs ordine, vostro ordine, riferimenti, rif. ordine, your order, your ref, customer order, order no, po. Supplier (dropped): offerta, offer, preventivo, nostro, ns., our ref, documento, codice cliente, customer code. An entry matches at the start of a word and may continue ("vs. rif" → "Vs. riferimento"; "our ref" does not match inside "your ref"); entries of two letters or fewer ("po") must be a whole word ("Posizione" is not a PO). A label that matches both lists, or neither, says nothing.
- **Rule** (`read.choose_order_ref`, result in `ConfirmationDocument.order_ref` and `order_ref_source`). Only readable references count (`parse_order_ref` not None); those with a supplier label are dropped; the same (number, series) written twice counts once. Exactly one with a customer label → that one (`label`). No customer label, exactly one readable reference left, written without a label → that one (`only_one`). Otherwise no reference: `ambiguous` when candidates remain (two unlabelled references, two customer labels, or a reference under an unknown label such as "Commessa"), `none` when nothing readable is left. Conservative on purpose: step 3 sends `ambiguous` / `none` to "to check".
- **`parse_order_ref` stricter.** A number with letters glued right before it ("AB12345", letters + 6 digits) is a supplier code, not a reference → None. "8036", "473/C", "473 / C", "2025/8036", "O 2025/8036", "8477 del 14/11/2025", "Ord. n. 8036" are still read; earlier cases unchanged. Side effect: "O2025/8036" written without the space is no longer read (not seen so far).
- **Same code in both item fields.** With `item_fix = "no_innova_code"`, an `innova_item` equal to `supplier_item` (trimmed, upper case) becomes None: the model copied the supplier's code into both.
- **Stability check, `--repeat N`** in `try_confirmation_reader.py` (1 to 5, default 1). The same PDFs are read N times; stdout keeps the first reading as before; stderr says per field whether the value was the same in every reading: header (chosen reference, its source, document number) and per line (Innova item, supplier item, quantity, price, date, date kind), compared by position; documents or lines missing in some readings are named. Field names and positions only, never values. Answers change from one run to the next on the same PDF (no `temperature` control on Haiku 5.5), so this tells which fields need checks in code.

## 2026-11-17 — Order confirmations, step 2d: cleaning after the third real run; the consent guard comes next
- **Empty markers.** Haiku wrote "N/A" in place of a missing code. In every text field of the reading, a value that after trim and in any case is one of "N/A", "NA", "n.a.", "n/a", "-", "--", "—", "none", "null", "nd", "n.d." becomes None, recorded in `coerced` as `empty_marker`. Values that only contain such text ("-5", "n.d.r.") are kept.
- **References without digits are dropped at once.** Asked for every header reference, Haiku also returned a person's name (labelled like "Your reference"). A header reference whose text has no digit is removed in the schema validator, before the choice: it never reaches the reading or any output. The same rule clears a line's `innova_order_ref`. Prompt `conf-v4` adds: report only reference NUMBERS, never names, emails or phone numbers, even when labelled as a reference; the schema descriptions say the same.
- **Currency.** `currency_text` is kept only when, trimmed, it is at most 5 characters of letters or €, $, £ ("EUR", "EURO", "€", "CHF"); a comment ("Valuta (blank; ...)") becomes None.
- **Next step, not in this PR: the consent guard.** Dev's 16 Nov decision allows cloud LLMs only behind the consent guard (#52, `cloud_clearance`, not merged yet). The confirmation extractor (`steps/shared/llm/anthropic.py`) is not wired to it here. Next: one Haiku client behind the guard, shared by the confirmations and the other cloud steps, to decide with Munir. Until then the extractor stays off by default and no real call is made.

## 2026-11-17 — Follow-ups of the #46 review (PDF attachments)
- **Date reader, "month name + number".** The number must not be a decimal or carry a unit ("may 12 units", "marzo 15 pezzi"), and the names that are also common words (may, mai, march, mars) count only with an ordinal, a year, a label / preposition before them, or alone at the start of a line (a date cell). The +18 events the loose pattern gave on the body-only run are to re-measure on silver.
- **`num_ctx` per prompt version.** Default 6,144 for body-only runs (v3, silver's `ask()` value: the prompt is ~12.4k chars ≈ 4.1k tokens, ~2k left to answer) and 16,384 only with `read_pdfs` (v3pdf). Why not 16k for both: a larger window costs VRAM on the shared GPU and changes the run against silver's v3 baseline. An explicit `extract.num_ctx` still wins; `ctx_full` uses the effective window.
- **`explicit_pdf` in `delay_events` (S8 question, decided now).** The extraction store keeps `explicit_pdf` (`extract_lines.date_status`, so the pilot can measure PDF-only dates apart); the Part A `delay_events` table written by the nightly `events` step carries `explicit`, a value the contract has (`clean.contract_date_status`, applied in `package_events.events_table`). Why: Part A is generated on silver and authoritative, so the app maps to its values and never extends them, as it already does for `selection_reason` and `sender_role`.
- **Terms-and-conditions pages.** A page under a terms title is dropped only when it holds no item code, PO reference, quantity, calendar date or week number (it used to check only item codes and PO references). Relative phrases ("60 giorni", "fine mese", weekdays) do not keep a page: they are on nearly every Italian terms page (payment terms, notice periods), and keeping those pages would put pages of prose into the 12,000-char PDF budget. To measure on silver: how many more terms pages are kept.


## 2026-11-17 — Order-level events carry the PO line's item (audit 2, finding 1)
- **Question.** An order-level row copied the email line's `item` (unknown, null or another part) onto every PO line of the order. The engine reads `coalesce(d.item, p.item)`, so it could compute impact for the wrong part.
- **Choice.** Each fan-out row takes its PO line's `item`; `item_raw` keeps what the email said. `event_key` does not contain the item, so keys are unchanged.
- **Replay.** `item` is now a reference column and an agreement column; codes compare on `upper(trim())`. Real replay (strict, counts only): 562 of 754 joined rows agree on `item`; every other count unchanged.
- **Silver's rows.** Checked read-only on the v3c package: silver's 223 order-level rows never carry their PO line's item (204 null, 19 another value); its 593 line rows always do. So silver has the same behaviour, mostly harmless there because a null falls back to the PO line in the engine. The item disagreements on order rows are expected.

## 2026-11-17 — Shared sender domains and the empty sender key: held back (audit 2, finding 2)
- **Built and tested, not committed.** `SenderConfig.shared_domains` (default empty) and an empty sender key are never learned and never answered; two builder counts. Gate green (2,021 tests), synthetic PARITY in both modes.
- **Why held back.** The overnight rule was "the real replay stays identical". It does not: 141 real emails have an empty sender key, and they were pooled as one sender. Event totals, the per-level comparison and the agreement stay identical (1,136 events, 716 on silver's PO line), but the builder's counts move: 130 fewer mapped-sender emails, 21 lines from `llm_order+rule_link` to `llm_order`, 6 fewer order-word rule links, 1 line more `item_main_supplier_multi`, 1 fewer `supplier_item_qty`.
- **Measured split.** With only the shared-domain half (empty key still pooled) the replay is identical to the last byte of the summary. The whole difference is the empty-key half.
- **For the owner.** The change is the audit's fix and moves no event on the replay. Decide whether to take it; the patch is in the overnight scratch folder (`t02-shared-domains-empty-key.patch`, code and tests only, no data).

## 2026-11-17 — Own-PDF text in the delay-event builder; `explicit_pdf` written as `explicit`
- **Question.** Step 2 confirms a date found only in the email's own PDF (`explicit_pdf`), but the builder never received PDF text, so under `source: store` such a line had no confirmed date. And Part A's `date_status` lists no `explicit_pdf`, so writing it would break the contract check.
- **Choice.** `EmailInput.pdf_text` (default empty) carries the own PDFs' text, built by one helper, `attachments.own_pdf_text`, which step 2 now uses too (forwarded PDFs never count). In `delay_events` the status `explicit_pdf` is written as `explicit`; the builder's line rows keep `explicit_pdf`. Part B note: B13 in `data-contract.md`.
- **Not done.** No reader fills `pdf_text` yet (the S8 store reader must); the link replay passes none, so its numbers do not move.

## 2026-11-17 — Rule links: whitespace collapsed, package years and item fixes computed once (audit 2, findings 3 and 11)
- **Question.** The order patterns put several `\s*` side by side; on a long whitespace run they backtrack cubically (an order word + 1,600 whitespace characters took 17.6 s; the cut is 8,000), so one email could stall the nightly. Separately, the package's order years were recomputed for every email, and `fix_item` scanned the whole catalogue twice for every unknown code.
- **Choice.** After the `rule_text_chars` cut, every whitespace run becomes one space; no pattern distinguishes one space from a longer run, so the links are the same (tested on spaces, tabs, newlines and mixed runs, before and after). The patterns themselves are unchanged. `PackageIndex.years` is computed once when the index is built, and the catalogue part of `fix_item` is memoised per code (the supplier-code map part depends on the date and accounts and is not).
- **Assumption.** A `PackageIndex` is not changed after it is built (true for every caller today).
- **Check.** Real link replay (strict): summary identical to T01's, and its run time fell from about 120 s to 18 s on this laptop.

## 2026-11-17 — Overnight build: side lanes (Today groups, confirmation check, simulation, cloud guard)
- **Today groups (#54, T16).** Late / Confirmed / Open question are a separate row of counters above the source/urgency/link counters, each a URL filter (`group=…`, default `all`), plus a group pill on every row. Filtered in the browser like urgency (the `/ui/events` call and its ranking are unchanged). `group` / `by_group` are optional in the zod mirror; without `by_group` the row is hidden. The export does not take the group filter yet.
- **Order-confirmation check (#53, T19).** The prototype's `compare.py` → `steps/s03_po_line/confirmation_check.py` and `verify.py` → `steps/s02_delay_event/confirmation_verify.py`, deterministic, typed, thresholds in `ConfirmationConfig` / `VerifyConfig`. The date is compared with `d_original`, never the current due date. Verify takes text (no PDF library). **Not wired yet**: prompt mode, PO adapter and UI wait for the planner session (20 Nov) and Jacopo. Open question for Jacopo: is the PO line's price gross before discount? Parts that do not sum to the PO quantity are not a split (as in the prototype). Test values are invented; nothing was copied from the prototype's sample inbox or tests.
- **Simulation (#51, T14).** `innova-agent simulate` / `sim-compare` (`make simulate`, `make sim-compare`). Its own root, one package copy, day files of counts plus a hash; `digests/<D>.json` holds one-way hashes so two runs can be compared without writing ids. The root is refused inside the repo, the source package or DATA_DIR (either direction); without `--resume` an existing sim is never overwritten; no timings in its logs (byte-equal reruns). `--source store` is refused in the CLI until the S8 store reader exists.
- **Cloud guard and Haiku provider (#52, T17–T18).** The official `anthropic` SDK as an optional `cloud` extra, imported only when a real client is built (typed errors, retries, API version, tool and structured-output types; tests inject a stub client, no SDK or key). The guard asks for the consent reference, the agent in `CLOUD_LLM_AGENTS` and a key **on every machine, fixtures included**. A refused cloud call falls back to the rules answer. Thinking blocks are kept per provider instance within one conversation. Structured output gets a copy of the schema with closed objects. `LLM_PROVIDER` is `Literal["fake","ollama"]` (a typo fails at start-up); `haiku` is chosen per agent (`AGENT_*_PROVIDER`). One SDK retry. No real call was made. The agents layer exists (`innova_agent/agents/`) and the assistant goes through the provider factory (same result while the new settings are empty); the audit row per answer waits for a DB session in the assistant endpoint.
- **T02 held back.** The shared-domain half keeps the live replay identical; the empty-sender-key half changes builder counts (141 emails with no sender). The patch is on the data machine (`unsupervised_2026-11-17/t02-shared-domains-empty-key.patch`) for the owner to choose.

## 2026-11-17 — Decisions and draft uses posted with `event_key`; 409 on a stale page (T04)
- **Question.** The route key (`announced-<event_id>`) is a night row number. After a new night the same key can name another event, so a decision posted from a page left open overnight would be logged on the wrong event.
- **Choice.** `event_key` is **required** in the body of `POST …/decision` and `POST …/draft-use` (plan decision 2). When it differs from the event the route key names now, the agent answers 409 before any audit row is written; the draft-use row also stores `event_key` in its details. The web posts the `event_key` of the detail it rendered and shows "the data was updated, reload the page" on 409 (`decisionFailure` in `lib/events.ts`); the draft box keeps its generic "not logged" toast.
- **Web schema.** `EventDetail.event_key` is now required in the zod mirror (the agent always sends it since 16 Nov); the other mirrors keep it optional.
- **Not run.** Playwright: no browser installed on this machine and no network to download one. The vitest covers the 409 message; the API tests cover 200 / 409 (no row) / 422 for both endpoints, and a page left open across two nights.

## 2026-11-17 — #59 follow-ups: date pattern, terms pages, context window, old store (T06)
- **Replaced on 19 Nov by #60** (merged into `dev`): its date reader, terms-page rule and `num_ctx` defaults are the ones in the code; this branch took them when `dev` was merged in. Kept from here: the builder's own-PDF text and the context-window floor test.
- **(a) Month first, English only.** `NAME_DAY` ("November 26, 2025") now matches only English month names, and never when a unit word follows the number (`units`, `pcs`, `pz`, `pezzi`, `kg`, `m`, `days`, `giorni`, `weeks`, `%`, …). Italian, German and French write the day first, where a name before a number was a quantity or a duration ("mai 15 giorni", "marzo 15 pezzi"). Day-first forms keep every language. **Replay (strict, after (a)):** 1,136 events, 716 of 816 on silver's PO line; the summary is identical to T03's (0 differing keys), so (a) is kept.
- **(b) Terms pages.** A terms-and-conditions page is dropped only when no line has an item code, a PO reference, a quantity or an **explicit** date (plan decision 4); relative periods ("30 giorni", "2 settimane") are common in terms and do not keep the page.
- **(c) `num_ctx` optional.** Unset: 6,144 for prompt v3 (body only, silver's window), 16,384 for v3pdf; an explicit `extract.num_ctx` wins and sets both (e.g. 16,384 for the evaluation run). `ExtractConfig.context_window` feeds both `build_extractor` and `ctx_full`. This lowers the default body-only window from 16,384 to 6,144, as the 17 Nov review asked; the private `nightly.yaml` already pins 6,144.
- **(d) Old store.** Test only: a store with the full pre-PDF `extract_runs` layout and a reading opens, gains the four columns as nulls, keeps its rows and done ids, and opens again unchanged.

## 2026-11-17 — Fake provider refused on real data; a provider down fails the extract step (T07)
- **Fake provider (plan decision 5).** `run_nightly` refuses the whole night (`NightlyConfigError`, exit 2) before any step when `extract` runs with `provider: fake`, no extractor is injected and the data is not marked synthetic. The mark is `export.synthetic` when the config has an export section (even on an extract-only night), else the current package's manifest; no package counts as real. `MACHINE=laptop` is exempt (the data lock already refuses real data there).
- **Provider down (plan decision 6).** `status()` is asked first when the provider has one (Ollama, fake), and only when there is at least one email to read: a night with no new mail does not fail because the GPU server is off. Then `extract.provider_down_after` (default 3) consecutive provider errors, or every email of the run failing at the provider, raise `ExtractError`; the step fails, the night's package is removed and `current` stays. The emails of that run of errors are **not stored**, so they keep their attempt count and are read the next night. Readings stored before the outage stay (insert-only). Errors that are not provider errors (invalid JSON, store errors) keep today's handling, and a provider error followed by a success is stored as a failure, as before.
- **Assumption.** "Provider error" = an exception from `extract_json` (the existing `provider_error:<class>` reason); no distinction between a timeout and a refused connection.

## 2026-11-17 — One nightly at a time; the nightly's day in Rome (T08)
- **Lock.** `run_nightly` holds an exclusive, non-blocking `fcntl.flock` on `<output_root>/.lock` (`steps/shared/stores/lock.py`) from before its first write to its end. A second run is refused at once (`RunLockedError`, CLI exit 2) and writes nothing; the lock file itself is created once and never deleted (deleting it would let two runs lock two different files). The kernel frees the lock when the holder's file closes, so a crash or kill leaves no stale lock. Non-blocking, not waiting: a cron run that meets a manual one should fail loudly, not run late.
- **Rome date.** `innova-agent nightly` without `--as-of` takes `today_in_rome()` (as the API and the web do) instead of the host's `date.today()`; run ids and log timestamps stay UTC.

## 2026-11-17 — `export_date` follows the data; last complete day in the meta (T09)
- **Question.** The nightly stamped `export_date = as_of`, so an ERP copy that ends 31 Dec 2025 run in Nov 2026 let the app accept any 2026 day and show it empty, with no "data ends" notice (audit 3, item 4).
- **Choice (plan decision 7).** The export computes `data_through` = the latest order, receipt, completion or shipment date not after as_of (planned dates and future values ignored). `export_date` = `data_through` when that is more than `export.fresh_within_days` (default 7) behind as_of, else as_of: a normal weekend or holiday gap does not move it. The manifest also gets `run_date` and `data_through`; the reader accepts manifests without them (data-contract B14).
- **Last complete day.** `ContractData.last_complete_day` = min(`export_date`, `run_date` − 1): the day before the run while the data is fresh, the data's end when stale; `export_date` for packages without `run_date` (fixtures, silver's exports, older nightlies). `EventsMeta` exposes it with `data_through`. **Today's default day is unchanged** (plan decision 4 is still Proposed); an empty day after the last complete day only shows a link to it.
- **Side effect noted.** The weekly score reads `export_date` to choose live features (`monday >= export_date`); on stale data that is now true every week, which matches the data (no later snapshot exists).

## 2026-11-17 — Shared sender domains taken; the empty sender key stays for the owner (T02a)
- **Taken.** The shared-domain half of the held-back T02 patch: `SenderConfig.shared_domains` (default empty; entries trimmed and lower-cased; an empty entry or a domain that is also a forwarder or supplier override is refused). A listed domain is never learned and never answered (`accounts_for` empty, never a forwarder); the builder counts `sender_key_ignored` and `sender_evidence_not_learned`. One commented line in `nightly.example.yaml`.
- **Left for the owner.** The empty-sender-key half is **not** applied: an empty key is still pooled as one sender, as before, and a test pins that. It moves the real replay's builder counts (141 emails without a sender key; see the T02 entry above).
- **Replay (strict).** Identical to T03's summary (ignoring `commit`); with the default empty list nothing changes.

## 2026-11-17 — Overnight build: storage foundations, S8 and the readings import (#50, #49)
- **Store core.** One DuckDB file per kind of data, opened through `steps/shared/stores/core.py`: numbered SQL migrations, recorded in `schema_versions` with their sha256; only `CREATE TABLE/VIEW/INDEX` and `ALTER TABLE … ADD COLUMN` are allowed (DROP, DELETE, UPDATE, INSERT, RENAME, ATTACH, COPY, … refused); a copy of the file before any migration; an applied file whose checksum changed is refused. One writer per store (DuckDB allows one read-write process; the nightly lock runs one batch job at a time). A column named `commit` is `git_commit` because the guard refuses the keyword.
- **Run catalog** (`runs`, `run_steps`, `run_inputs`): insert-only, so a run's row is written once, when it ends (ok or failed). **Originals registry** (`REGISTRY.json`: path, bytes, sha256, class): re-registering a file with a different checksum is refused unless `--replace`. Size-and-mtime-only tracking (for the v2 notes file) is not built yet. Neither is wired into the nightly yet; no real file was registered.
- **Readings store** keyed by `(provider, model, prompt_version)`: Qwen and Haiku readings sit side by side; a key holds at most one successful reading; no link columns (linking changes with the package, the reading does not). Not used by `extract` yet (wiring: `extract.readings: legacy|v2`, default legacy).
- **Mail store (S8):** no address, no To/Cc, no attachment file names. New mail gets `email_id = "m-" + sha256(Message-ID)[:32]`; imported mail keeps the export's id through `message_ids`. First copy wins. The readings store's `message_id` holds the mail store's `email_id` (1,711 parsed rows share a Message-ID, so it cannot be the join key). The Rome date counts: 23:30 UTC on day D belongs to D+1 (the replay used each email's own zone).
- **Store-backed reader** (`StoreEventInputs`): every email sent on or before as_of, lines in stored order with `line_nos`, own-PDF text only, replies resolved to the parent's first stored copy; a store night gives the same delay_events and keys as the in-memory path (tested). `simulate --source store` takes `--mail-store`, `--readings-store`, `--reading-key`; the key is part of the sim identity. The nightly CLI does not build it yet; `delay_events.source` stays `export`.
- **Readings import:** `innova-agent readings-import` keeps the export's `i` as `email_id`, copies the model fields and cleaned lines under the given key, writes the batch row last (resumable) and refuses the same file + run twice. Its inputs count as real data (machine lock applies); stores inside the repo are refused; run metadata (raw JSON, tokens, seconds, truncated) is not copied. The real import is the owner's run (start with `DRY_RUN=1`).

## 2026-11-17 — The nightly wired to the stores, all off by default (#50, #49)
- **Settings.** `stores.root` (mail, readings, catalog files under it), `originals_registry`, `extract.readings: legacy|v2` (default legacy), `delay_events.reading_key`. The config refuses `readings: v2` without a root and `source: store` without `readings: v2` or a key, so a half-set store night fails at load time, not after the export. Without them a night is byte for byte the night of before (tested).
- **Originals first.** After the lock and before `current` or any table is read. A configured registry that does not exist fails too (a typo must not switch the check off). Log: counts and kinds only. A failed check writes nothing to the mail or readings store; it is recorded in the catalog as a failed run (the catalog is lineage, not data).
- **Catalog never decides the night.** A write failure is logged as step `catalog` (class name) and the catalog stops for that run; the night's outcome and error stand. A refused night (machine lock, fake provider) gets a `failed` run row and is then refused as before; it adds no journal line, so the default log is unchanged. `config_hash` = sha256 of the validated config (paths resolved), not of the file text; `git_commit` reuses link-replay's helper.
- **Extract v2.** Mail goes into the mail store after the PDF pass (so a read email keeps its own PDF text); mail dated after `as_of` is deferred to its night instead of being stored without PDFs (first copy wins would keep it PDF-less). Readings keyed by (`extract.provider`, `extract.model`, v3|v3pdf), `message_id` = the stored first copy's `email_id` (an imported email keeps the export's id), `run_id` = the night's run id. The cleaned item is stored, not the catalogue-fixed one, and no candidates: linking is the events step's. `extract.duckdb` is not written with v2. Limitation: mail first stored while `read_pdfs` was off never gets its PDF text later.
- **Lazy store reader.** The CLI passes `LazyStoreEventInputs`, which opens the two stores read-only at the `events` step, not before the run: `extract` writes the same files earlier in the same process (DuckDB refuses a read-only connection beside a read-write one), and on the first night they do not exist yet. A missing store fails `events` with an `EventsError` naming the store kind. `write_delay_events` still fails loudly without a reader.
- **Not done.** No flip of `source` in any shipped config; no real registry, import or store night (owner's runs, `docs/reference/nightly.md` §3b).

## 2026-11-17 — Overnight build: simulation mode in the app (#51, #54)
- **On only when configured:** `SIM_ROOT` and `SIM_ID` (both empty by default). Off → the UI and API behave exactly as before (tested).
- **The clock is an append-only audit row** (`sim_clock_set`, entity `sim` / sim_id, details `{day}`); the latest row wins; with no row the clock is the first simulated day. Every role may read it (the band and the default `as_of` need it); only admin and mrp_controller (stored role; the legacy controller is the same role) move it.
- **◀ ▶ only change the day being viewed, never past the clock;** "Time pass" and "Jump to day" move the clock; "Go" on `/simulation` moves the clock to that day and opens Today.
- **Every action recorded during a simulation is tagged** with `details.sim_id` (decisions and draft use), so simulated decisions never mix with live ones; no migration.
- **A configured but unreadable simulation returns 503,** never silently "off".
- Not done: the `SIM_ROOT` mount in Docker compose and `.env.example` (deployment change, for the owner); a "recorded in simulation" line on the event page; the compare view.

## 2026-11-17 — Agent audit rows, Email agent, simulated decisions on the event page (#52, #51)
- **One `agent_run` row per assistant answer and per generated draft** (`agents.base.DbAgentAudit`), entity type `event`, entity id = the item's `event_key` (stable across nights; the route key is not). Details are names, counts and hashes only: agent, provider, model, cloud flag, consent reference, source, fallback reason, tool names, registry trace hashes, token counts, duration; drafts add language, drafted, refused reason; `sim_id` in simulation mode. Never the question, answer, subject or body.
- **The rules path writes the same row** (provider `none`), so every answer is counted, not only model answers.
- **A database that is down costs the row, not the answer or draft:** the failure is logged (agent and exception type) and rolled back. Chosen over 503 because the panel and the draft are read features; decisions and draft use still answer 503 (their row is the point).
- **Actor:** the assistant body takes an optional `actor` (the web sends the planner's email); the draft GET has no body, so its rows use actor `agent`. The web fetches both languages, so one page view writes two draft rows.
- **The assistant goes through `AnalysisAgent`:** an error escaping the model loop now ends in the rules answer (`fallback_reason: agent_error`) instead of a 500. Same output otherwise.
- **Email agent:** wraps `draft_supplier_email` unchanged; provider from `factory.provider_for("email")`; a cloud refusal or an error outside the tool gives the plain template through the same numbers check (a `TemplateOnly` provider that declines the rewording). Same draft as before while `AGENT_EMAIL_PROVIDER` is empty (table test on the fake provider, every announced item, both languages). A link-by-hand item runs no agent and writes no row.
- **Event page in simulation mode:** `GET .../decisions` returns `sim_id` per entry and the log says "Recorded in simulation <6 characters>" / "Registrata nella simulazione …"; `/ui/events-meta` gains `sim_id` (additive). `DecisionLog` moved out of the page into `components/events/decision-log.tsx` so Vitest can render it.

## 2026-11-19 — A rule link alone is medium confidence (evaluation gate G2)
- **Measured** on the live replay of 18 Nov (strict mode, 4,728 saved readings, aggregates only), grouped by the app's own link method: high links agreed with silver's PO line on 369 of 376 joined events (98.1%). The one high method under 95% was `rule_link` alone: 32 of 36. On its 4 differences silver used the thread link; the receipts could not tell the picks apart (2 ties, 2 never received).
- **Choice:** `rule_link` moves from high to medium (`steps/s03_po_line/link.py`). `llm_order+rule_link` stays high (120 of 120). Effect: 55 events move to medium, so they get a planner check before any draft; high-link agreement becomes 337 of 340 (99.1%). Same events, same PO lines, same impact.
- **Why not change the tie-break of `supplier_item_multi`** (31 of the 38 events on another PO line, 30 of them linked by silver's v1 rule): that rule `supplier_item_open` picks the line whose current due date `d_due` is closest to the email. `d_due` is a final value, so that pick uses hindsight. Scored on the actual receipts, the app's rule (earliest original date) was the best of four rules that use no hindsight: mean gap 7.3 days, 77% within 7 days (others 9.6–12.3 days). Kept; these events are medium already.
- **Gate G2 is measured without silver's hindsight links:** agreement on same-key rows is 716 of 754 (95.0%) with them and 716 of 724 (98.9%) without the 30 rows silver linked by `supplier_item_open`.

## 2026-11-19 — `CLOUD_LLM_CONSENT=false` passes the cloud guard
- **Question:** any non-empty consent text cleared the guard, so `false`, `0` or `off` allowed cloud calls and went into the audit rows as the consent reference. **Choice:** `machine.cloud_clearance` refuses a consent that, trimmed and lower-cased, is one of 13 switch words (`false`, `true`, `0`, `1`, `no`, `yes`, `off`, `on`, `none`, `null`, `n`, `y`, `-`) or is shorter than 6 characters. **Why the guard and not a Settings validator:** a validator fails at start-up, so a harmless `false` would take the whole app down; a refusal only keeps the cloud closed (the agents fall back as for an empty consent). **Why no pattern:** the reference is free text chosen with Innova (an NDA id and date today); a word list plus a minimum length stops the switch mistake without fixing a format. The message is one fixed text per agent and never holds the value (tested by equality).

## 2026-11-19 — The fake provider on real data when `MACHINE` is unset; the mailbox under the machine lock
- **Question:** `require_real_provider` exempted `MACHINE=laptop` (also the value when `MACHINE` is unset) on the ground that the data lock refuses real data there. The lock only looked at the export (when `export` is in the steps) or at an existing `current`. An extract-only night with no `current` passed both checks: the fake provider read the mailbox and stored empty readings as `ok`, so those emails were never read again under that key. The same gap let `provider: ollama` read a real mailbox on a laptop profile. **Choice:** the laptop exemption is gone; only an injected extractor and data marked synthetic (`export.synthetic`, else the current package's manifest) are exempt. **Why:** the machine name says nothing about the mail, and the mail file carries no synthetic marker of its own.
- **The mailbox is an opening point of its own.** `require_machine` asks `ensure_allowed` about the mailbox path on every night with `extract`, after and independently of the export / `current` check (a separate `if`, not a third `elif`). **Why not `elif`:** it would be skipped whenever a `current` exists, so on `MACHINE=local` a real mailbox outside `REAL_DATA_ROOT` would open next to an allowed `current` inside it (tested). The synthetic marker used is the night's (`_synthetic`); a mailbox with no path (`imap`, `graph`, not implemented yet) is asked with `output_root`. The refusal is the lock's existing message (it names the path, as for a package); its format is unchanged.
- **Effect on the tests:** 1 existing table row changed its expectation (laptop, fake, export marked real: now refused); no fixture needed a synthetic mark.

## 2026-11-19 — The night is stuck on emails that always time out (T07)
- **Question:** a provider failure is held and stored only after a later answer; `provider_down_after` failures in a row, or every email of the run failing, raised with nothing stored. So 1–3 emails that always time out never got an attempt counted, `max_attempts` never applied, and they headed the list (oldest first) and failed the step every night. **Choice:** at both raise sites (one helper, `_store_timeouts_or_fail`), when every held failure is a timeout, the provider is proven alive and the allowance is not used, the group is stored as failed (`provider_error:<class>`, an attempt counted) and the run goes on. Connection and HTTP errors behave as before.
- **A timeout is an exact set of class names:** `ReadTimeout`, `TimeoutError`, `HaikuTimeout`, `APITimeoutError`. **Why not "contains Timeout":** `ConnectTimeout` and `PoolTimeout` mean the server could not be reached; they keep the provider-down behaviour (step fails, nothing stored).
- **Alive** = a reading in this run, or a `status()` asked after the failures that reports reachable + model available with `ProviderStatus.probed` true. `probed` is a new field (default true); `HaikuProvider.status()` returns false because it makes no network call, so its answer proves nothing. A provider with no `status` is no proof either. Effect: on Haiku with no reading in the run, timeouts still fail the step as before.
- **The allowance is one group and comes back after an answer** (not once per run): a second group of slow emails after the provider answered in between is stored too (the likely shape of a night with large PDF prompts). **Bound:** at most 2 × `provider_down_after` timeouts with no answer between them; the second group fails the step and is not stored, so a hung server costs at most 2 × N × `timeout_s`.
- **Risk kept:** a hung server that still answers its status costs up to N emails one attempt per night; after `max_attempts` such nights they are skipped (counted as `max_attempts`).

## 2026-11-19 — Migration guard bypass (stores)
- **Question:** `check_migration` stripped comments, then literals, with two regexes and split on `;`; `open_store` then ran the file's original text. Measured on an in-memory DuckDB 2.0.0 with an invented table: 5 forms passed the guard and dropped the table (a `--` or a `/*` … `*/` inside literals, a dollar-quoted string, an escape string, a line comment ended by a carriage return).
- **Choice, layer 1: DuckDB splits and types the statements** (`extract_statements` on an in-memory connection). Only the types `CREATE` and `ALTER` pass; a file that does not parse is refused (the message keeps the error class only, DuckDB's text quotes the file). **Why:** the guard can no longer split the file differently from the database.
- **Layer 2: the text rules stay** (`ALLOWED` / `FORBIDDEN`, unchanged), run on each statement. **Why:** DuckDB types `CREATE MACRO / SECRET / SCHEMA / SEQUENCE / TYPE` and `CREATE TABLE … AS` as `CREATE`, and `ALTER … DROP COLUMN`, `ALTER … RENAME` and `COMMENT ON` as `ALTER`. The rules run on the statement's text with strings, quoted names and comments taken out in **one pass** (one alternation, leftmost wins), never on the raw text: a statement's text carries the comment that follows it, and a comment may hold a forbidden word. No bracket alternative: DuckDB has no bracket names.
- **Refused outright in a migration:** dollar-quoted strings (`$$`, `$tag$`, so also a name with two `$`), escape strings (`E'…'`) and nested block comments. **Why:** these are the 3 places where the one-pass reading and DuckDB's could still differ inside one statement (DuckDB nests block comments); our 3 migration files use none. A line comment ends at a carriage return too, as in DuckDB.
- **What is checked is what runs:** `open_store` runs the statements one by one from the same checked list (`_checked`, called again at apply time), in the same transaction as before, instead of the whole file text. `check_migration` keeps its signature and its return value.
- **Checksums unchanged:** the sha256 is still that of the whole file text; no `.sql` file was edited (3 files, 5 / 4 / 4 statements, all load).
- **Known and left as it is:** `CREATE TABLE name (cols) AS SELECT …` (a column list before `AS`) matches the `CREATE TABLE name (` shape, as it did before; it only adds a table. The old message for a refused shape still quotes the first 60 characters of the stripped statement (our own SQL files, not data).

## 2026-11-19 — Select guard: strings it could not read (export, data shell)
- **Question:** `check_select` used the same two regex passes. Measured on a writable in-memory DuckDB: a dollar-quoted string or an escape string holding one quote hid a `; DROP TABLE …` (the query came back unchanged and the table was dropped); and a literal holding `--` came back cut (`'a--b'` → `'a`), so a correct query failed at the source. The read-only connection is still the real barrier.
- **Choice:** one pass (one alternation, leftmost wins: escape-string opener, dollar quote, literal, quoted name, bracket name, line comment, block comment). The checked text has strings and names blanked; the returned text is the original minus the comments that pass found.
- **Refused before anything else:** an escape string (`e'` / `E'` not preceded by a letter or `_`, so `DATE'…'` passes) and a dollar quote (`$`, word characters, `$`: the tag may hold digits and non-ASCII letters, so the pattern is wider than `[A-Za-z_]`). Both are looked for outside ordinary literals and quoted names: `'US$ 5 $'` passes.
- **`$` in names:** one `$` passes (`col$name`); a name with two (`a$b$c`) is read as a dollar quote and refused. **Why:** conservative; no query in the repo's configs or tests uses `$` in a name.
- **Added beyond the brief, same hole:** a quote inside a `[bracketed]` name is refused. The bracket alternative is kept for SQL Server names, but on DuckDB and Postgres `[` opens a subscript, so `[…']')]` made the pass lose step with the database and hid a `; DROP TABLE …` (measured: dropped). Bracket names without a quote pass as before.
- **Not covered:** a source where a backslash escapes a quote inside an ordinary literal (MySQL's default, Postgres with `standard_conforming_strings` off). No such source is configured.

## 2026-11-19 — Simulate opens the readings store read-only
- **Question:** `simulate --source store` opened the readings store with the writing opener: a simulation could migrate the live store (with its `backups/pre-migration/` copy) and could not run while a night held the file. **Choice:** `ReadingsStore.read_only`, as the mail store one line above; a store behind the code is refused by the opener's existing check (exit 1, one line naming the store, the expected version and the path), before the simulation folder is created. **Why:** a simulation only reads; migrating is the night's job. No new message was added.

## 2026-11-19 — A wrong reading key no longer publishes empty delay events
- **Question:** with `delay_events.source: store`, a `reading_key` that matches no reading made every email "not read": the `events` step wrote an empty `delay_events`, the night said OK and `current` moved to it. "No reading under this key" and "no delay tonight" gave the same output. **Choice:** the store-backed reader counts the successful readings under its key and the keys in the store (`ReadingsStore.key_counts`); `write_delay_events` raises `EventsError` when that count is 0 while there is at least one email, before `replace_table`. The message holds the setting's name and the number of other keys, never a key's values (tested).
- **The count is store-wide, not cut at `as_of`.** **Why:** the 2025 simulation starts on days whose mail has no reading yet under a key that is read later; those days must run. A reader without the count (`InMemoryEventInputs`) is not checked, and its step counts are as before (`readings_for_key` is returned only when the reader has it).
- **"At least one email"** = emails sent on or before `as_of`, after the step's own cut. An empty mail store with an unknown key passes with zero events.
- **`extract_key_differs` is shown, not refused,** and computed in `runner.py`, which has both keys (`package_events.py` does not import `extract.py`). **Why:** linking an imported key, or a shadow run of another model next to the linked one, is legitimate.
- **Consequence, by design:** the first `source: store` night on stores with mail and no reading under the key fails at `events`; import or extract under that key first (`nightly.md` §3b). A night whose own extract stored only failures under a new key fails the same way.
- **Tests placed where the store helpers are:** the table `test_a_key_with_no_readings_fails_the_step` is in `tests/test_store_inputs.py` (there is no `test_package_events.py`), the run through `run_nightly` in `tests/test_nightly_stores.py`.
- **Left as it is:** a refused `simulate` leaves its simulation folder (status `running`), like any other failed simulation; the next try needs `--resume`.

## 2026-11-19 — Readings import: batch identity and an exact pre-flight
- **(a) The batch id holds the reading key:** `run:sha256[:16]:sha256(provider|model|prompt)[:8]`, and `has_import_batch(batch_id)` looks up the primary key. **Why:** the old check (file + run) refused a retry under a corrected key for ever, and the rows under the wrong key cannot be removed (insert-only). **No migration:** `import_batches.batch_id` is already the primary key and no real import has run, so no stored id changes meaning.
- **(b) / (c) Refuse, never remap.** One read pass over the mail store (read-only; a missing file holds nothing) runs before any store is opened for writing. An export id that names two different messages (stored, or twice in the file), or a message a nightly run already stored under its own id, refuses the import with nothing written. **Why:** the export's id is the event key (16 Nov), so giving a message another id, or keeping two copies, gives wrong readings on wrong emails. Rows sharing a Message-ID inside the export stay legitimate duplicates.
- **(c) counts only rows whose export id is not yet mapped under `silver-export`.** **Why:** a retry under a corrected key after nightly runs must pass; a night never stores a second copy of imported mail, so mapped rows cannot be the night's.
- **Same message:** by `normal_message_id` when either side has a Message-ID; two without one by `utc_naive(sent_at)`, both undated equal. **Case is not folded:** `normal_message_id` strips blanks and angle brackets only, and the store's own lookups are case-sensitive, so Message-IDs differing only by case are a conflict (refused). The brief expected them equal; the helper was not changed (conservative: a refusal writes nothing).
- **Dry run:** same pass, same refusal and exit code 1 as the real run; its counts line (with `emails_conflicting_id`, `emails_already_stored_by_nightly`) is printed first. Its `emails` / `emails_skipped` now count what the mail store already holds. The two new counts are printed by a dry run only: a real run that gets as far as its counts line has both at 0.
- **Order of refusals:** a real run reports the pre-flight before "already imported" (the readings store is not opened yet); a dry run reports "already imported" first, without counts. Both refuse.
- **Two reasons at once** are given in one message, joined by `; ` (counts and fixed words only).
- **Known and left:** the pre-flight opens an existing mail store with the reader's opener, which refuses a store behind the code's schema instead of migrating it. There is one mail migration today, so no store is behind.

## 2026-11-19 — Confirmation PDF reader through `HaikuProvider` and the cloud guard
- **Question:** the confirmation reader had its own httpx client (`steps/shared/llm/anthropic.py`) and 2 hand-run scripts that called the API with only a key from the shell: no consent, no agent list, no machine lock, no audit row. **Choice: one cloud path.** `HaikuProvider.extract_json_pdfs` replaces the client; `factory.cloud_provider` (also used by `provider_for`) stays the only place the cloud provider is built. The module, `build_pdf_extractor` (a silent fall-back to the fake) and `try_pdf_extractor.py` are deleted; the protocol, the fake and `PdfExtractionError` moved to `provider.py`.
- **The request body is unchanged** (`pdf_payload`: documents, then the text, one forced tool whose input is the answer, `max_tokens` 8192). **No `output_config`, no effort, no closed-object rewrite of the schema.** **Why:** this exact body is what the real confirmation runs used, the prompt says to record with the tool, and with a forced tool Haiku 5.5 answers with the tool call; structured output would change behaviour under an unchanged prompt.
- **Audit: no audit, no call.** The script runs as the Intake agent (`agents/intake.py`, `mode: confirmation`) and asks the audit table before the provider is built; a database that is down or not migrated ends the run (exit 2) with no cloud call. One `agent_run` row per reading, committed after each, entity type `confirmation` (`DbAgentAudit.entity_type`, default unchanged). The check reads the audit table, not only the connection, so a database without the table is also refused.
- **Entity id:** first 32 hex of the sha256 over the sha256 digests of the PDFs sent, in sent order. **Why:** the same PDFs give the same entity, and a file name (which can carry a supplier name) is never stored.
- **Source in the row:** `llm` only when the provider is a `HaikuProvider` and the reading is `ok`; `fake` for any other extractor; `none` with the status as reason when the reading failed. No new source value.
- **`error_type` carries the reason** for a `HaikuError` (`HaikuError:refusal`, `HaikuTimeout:timeout`, `HaikuError:api:RateLimitError:429`). **Why:** every cloud failure is now one class, so the class name alone no longer tells a refusal from a cut answer or a 429. The reason holds a type and a status code only. httpx errors are no longer caught by the reader: no extractor raises them any more.
- **Tokens of a refused or cut answer** are in the provider's `usage` counts (and so in the audit row), not in `last_tokens`: the shared `_call` raises before the answer is returned. The deleted client kept them in `last_tokens`; the reader never read them on an error.
- **The script prints counts only** (status, documents, lines, per field present / missing, tokens). The reading goes only to `--out`, and a path inside the repo is refused. The machine-lock refusal shows how many PDFs were refused, not their paths (a file name can carry a supplier name). The per-reading token lines moved from stderr to stdout.
- **The key is read from the settings only** (`.env`), not from the shell by the script. `--model` defaults to `HAIKU_MODEL`.
- **The SDK logger is kept at WARNING** (`anthropic`, next to `httpx` and `httpcore`): at debug level the SDK logs request bodies.
- **Not verified:** the first real call through the SDK transport. The body is the one of the earlier real runs, the transport is not; the `anthropic` package is not installed here, so the test that a real SDK client stops at the test guard is skipped locally. To run by the owner.

## 2026-11-19 — Confirmation check: "matched" only when something was compared
- **Question:** the verdict was `matched` whenever there was no mismatch, also with no lines at all, with every value blank, or when the PO line has no date (that path recorded no check). **Choice:** a third verdict `not_checked`: no mismatch and no check with status `ok` or `info`. `mismatch` is unchanged and wins. The result also carries `n_ok` and `n_unknown` (checks by status). **Why:** "nothing differs" and "nothing was looked at" must not read the same on the list.
- **`info` counts as compared** (a lower confirmed price): the two prices were read and compared, so the verdict is `matched`. `n_ok` counts status `ok` only.
- **PO line without `d_original`:** a `Delivery date` check with status `unknown` and "no date on PO", instead of no check. No note is added, and the line is left out of the "order of deliveries" comparison as before.
- **Scanned PDF (Q7):** `check_confirmation(..., text_verified=True)`; the result carries the flag and the verdict does not depend on it. The CLI passes the verify report's `text_layer`; without `pdf_text` no verification was asked and the flag stays true. **Why:** the values are still compared; how to show an unverified reading is the screen's choice.
- **Nothing is wired:** the module has no caller but the hand-run CLI, so no screen or stored value changes meaning.

## 2026-11-19 — Confirmation check: an unreadable email update keeps the PDF value
- **Question:** an email update whose value did not parse (a date without a year, a two-digit year, words, an empty value; a price or quantity that is no number) replaced the PDF value with nothing, recorded the old value in `pdf_values` and added no note: a later date announced in the email erased the on-time PDF date and the verdict stayed `matched`. **Choice:** parse first. Unreadable → the line's value, `pdf_values` and `email_quotes` stay as they were, and one note per update says the PDF value is kept. One rule for the three fields.
- **`parse_date` is not widened (Q8).** **Why:** the adapter should hand over ISO dates (the confirmation reader already resolves dates against the email date); guessing a year here could invent a date.
- **A field with an unreadable update is never `ok` (review change 17).** `apply_email_updates` records the field name in `ConfirmationLine.unread_updates`; in the quantity, price and date checks a would-be `ok` or `info` on such a field is `unknown` with "PDF value kept; email update not readable". A mismatch on the PDF value stays a mismatch. **Why:** the kept PDF value may be the one the email replaced, so a note next to an `ok` would still hide a delay. With the `not_checked` verdict, a line where nothing else was compared is no longer `matched`.
- **No conclusion from the kept value:** for such a field the "LOWER price: correct the PO in the ERP" note and the "earlier than requested" note are not written, and the line is left out of the "order of deliveries" comparison.
- **Split deliveries:** the quantity check of a PO line is one check over all its parts; an unreadable quantity update on any part makes it `unknown`.
- **Conservative, left so:** the field stays in `unread_updates` when another update of the same field on the same line is readable (that update is applied, and the check is still `unknown` unless it is a mismatch). **Why:** which of two updates is the supplier's last word is not known here.
- **The note quotes the email (`quote`)**, like the existing "could not be matched" note: it is a planner-facing note of the result, shown in the app, not a log line. The CLI does not accept `unread_updates` in its input (set by the check only).

## 2026-11-19 — Confirmation check: the price basis is read from the line amount
- **Question:** `effective_price` always took the discount off the printed price, on both sides. A supplier printing the net price next to its discount column was discounted twice: "lower than PO" and a note to correct the PO price in the ERP, on a confirmation that matches. **Choice:** `net_unit_price(price, discount, amount, qty, cfg)` returns the net price and its basis. With a line amount and a quantity the amount decides: price × quantity gives it → `net`; the discounted price × quantity gives it → `gross`; neither → no price (`inconsistent`). Without them: no discount → the price as it is (`no_discount`); a discount → no price (`unknown`, Q9). New fields `ConfirmationLine.line_amount` and `PoConfirmLine.line_value`, both default `None`.
- **No price from the basis = not checked,** as for a blank price: check status `unknown` ("net price not known"), one note naming the line, the side and the basis, never a mismatch, totals `complete = False`. `inconsistent` is treated the same: it also catches a misread number. A higher price on a line whose basis is not known is therefore not reported; the `not_checked` verdict and `n_unknown` are what show it.
- **Tolerance as two settings (review change 18):** `amount_tolerance_abs` 0.01 and `amount_tolerance_rel` 0.0005; price × quantity gives the amount when the gap is at most the larger of the absolute value and the relative share of the amount. The gap is rounded to 6 decimals before the comparison. **Why:** a gap of exactly one cent is 0.010000000000000009 for some pairs of numbers and would fail by its binary form only.
- **The PO side does not use `po_lines.line_value` (owner, 19 Nov, Q11).** A counts-only query showed that column equal to quantity × price on every PO line, and the export has no discount column: it would always say "net" and prove nothing. The adapter must not fill `PoConfirmLine.line_value` from it (written in the class docstring); the CLI passes `line_value` only when the input has it. Without it the PO price is compared as it is (no discount) or not checked (a discount). **Still to confirm with Innova:** whether the export's `price` is net of a discount.
- **`net` is tried before `gross`,** so when both readings fit (a discount too small to tell at the tolerance) the printed price is used.
- **An amount or quantity of 0 counts as not stated,** like a price or quantity of 0 elsewhere in the check (hidden values print as 0). A sixth basis `no_price` marks a blank price, so the existing "not stated" / "no price on PO" texts stay apart from the new one.
- **Beyond the brief:** the PDF's line amount is not used for a line whose price or quantity an email update replaced; the line follows the no-amount rule. **Why:** the amount belongs to the PDF values, so the new price would read `inconsistent` and a higher price announced in the email would not be reported.
- **Tests:** the shared fixture line with a 10% discount now carries its line totals on both sides (450.00), which is what says its prices are gross; `test_totals` is a table. No expectation of an existing test changed.
- **Known limits, left:** a unit price printed with two decimals on a large quantity can differ from the amount by more than the tolerance and reads `inconsistent` (not checked, with a note); the two settings are there to be set with Innova. The verify step does not yet check `line_amount` against the PDF text.

## 2026-11-19 — `haiku` as `extract.provider` in the nightly
- **Question:** how does the nightly read mail with the cloud provider without a second path around the guard? **Choice:** `extract.provider: haiku`; the runner builds the provider in the pre-flight (`require_cloud` → `factory.cloud_provider("intake", …)`) and hands it to the step. `build_extractor` raises for `haiku` and no longer falls back to the fake for an unknown value. **Why:** built at the step, a missing SDK or a refusal came after the export, outside a step ("failed at None"); the fake fallback would have stored empty readings as read.
- **An `api:*` error is not an email's failure.** Only `refusal`, `max_tokens` and `stop:<code>` become `model_stop:<reason>` (stored at once, an attempt counted, not "provider down"). Every `api:*` reason, 400 and 413 included, stays `provider_error`: three in a row fail the step, nothing stored. **Why:** a request the API rejects (schema, model id, a parameter) is rejected for every email; stored per email, the night would end OK and after `max_attempts` nights the whole todo would be skipped for good under that key.
- **`stop:` is accepted only as `stop:[a-z_]+`,** and `no_tool_use` is left out (it cannot happen on `extract_json`). **Why:** the reason is read duck-typed from any exception's `reason` (the step does not import the provider), and it is stored as the error code: a text that is not a code must not get in. Anything else stays `provider_error:<Class>`.
- **A cloud night must be bounded and explicit:** the config refuses `haiku` without `extract.model` (the default is Ollama's model name), with `readings: legacy` (keyed by message-id only) and without `limit` or `since` ("already read" is per key, so a first night would send the whole mailbox).
- **`ctx_full` by config, not by class:** null when `extract.provider` is `haiku`, else as before. **Why:** an `isinstance` test on the provider would change the value for scripted extractors (tests, evals). `tokens_in` / `tokens_out` are now filled for every provider that reports tokens.
- **`cloud_calls` counts failed calls too (Q3):** `HaikuProvider.usage.calls` now counts every attempted call, not only answered ones. The agents' audit rows (`calls`) read the same counter, so a run whose call failed now shows 1 call instead of 0. No existing test asserted the old value after a failed call; none changed.
- **Plan decision 11 for the nightly (Q3):** no Postgres `agent_run` rows. The per-call record is the readings-store row (provider, model, tokens), plus the journal line (`cloud`: agent, model, consent reference, calls and tokens) and the catalog step counts. **Why:** the nightly opens no Postgres today; one row per email would add that dependency to the night.
- **Beyond the brief:** the journal's `cloud` field also carries calls and tokens, and is written on a failed extract step too. **Why:** a failed step has no counts, and a night that failed after billed calls would otherwise leave no number.
- **Prompt unchanged (Q4):** the same `SYSTEM`, user prompt and `SCHEMA` go to both providers. Attachment file names go out only with `read_pdfs` on, which stays off in the nightly.
- **No probe (Q5):** `status()` makes no call (a probe would be billed), so a lone timing-out email with no reading in the run fails the night as before. `max_retries=1`: a timeout can cost 2 × `timeout_s`.
- **Not verified:** the first real call (structured output on the v3 schema). To run by the owner: 10 emails.

## 2026-11-20 — Stock in the impact engine (#1)
Plans: analysis, rules from the data, review (`plans_2026-11-20/02`–`04`, on the data machine). Owner: the 29 Nov demo runs with stock; a negative balance counts as 0 with a flag; minimum stock and reservations are not subtracted; no questions to Innova. Numbers are in `progress.md`.
- **One arrival, both runs.** The usable stock is one more arrival on the as_of day, in the run with the delay and in the baseline. **Why:** `delay_days` stays the extra shortage; stock never creates delay by itself. It can reveal a hit (a demand uncovered in both runs without stock becomes covered in the baseline only): legitimate, tested, not asserted away.
- **Default off, in the engine and in the app** (`STOCK_MODE`). **Why:** the fixtures carry `stock_projection`, so any other default changes today's results; parity, G1, CI and every test stay on `off`. "Byte-identical with stock off" was replaced by: every earlier column equal on every row, the five new columns null.
- **Effective date (C1).** The build dates a movement on `greatest(document date, creation day)`; documents dated 2024 but created later leave the opening balance and come back on their creation day. **Why:** a document posted late was not known on its document date. Later edits cannot be undone, so the label is "ERP stock as last edited, our estimate"; "no hindsight" is not claimed.
- **Truthful rows (C2).** Every reconstructed row has `snapshot_on = day`; no `source` column, no rollback for 2024. A 2024 `as_of` is unknown because the table has no row for it, not by a rule in code.
- **Item rule (C7).** The stock is read with the engine's event item (`coalesce(delay_events.item, po_lines.item)`); when it is not the PO line's item the stock is unknown (`unknown_item_mismatch`). **Why:** demand and other supply use the event item; stock of another item must not serve them.
- **Overlap rule (C8).** An event whose delayed line, or another open line of the item, is partly received at as_of gets stock unknown (`unknown_overlap`). **Why:** the received part is in the stock and the full quantity is still open supply; the alternative overstates cover. Lift when the package carries receipts by date. A first receipt with no last receipt yet counts as an overlap too (more conservative than the plan's wording).
- **Warehouse.** The delayed line's delivery warehouse; no fallback to the main warehouse (`unknown_other_warehouse`). The build counts the main warehouse and the warehouses whose component demand is **all** on subcontracted orders (the stricter reading).
- **Overdue demand (R9), with a switch.** Open component demand needed before the engine's window takes the stock first (`stock_overdue_qty`); `EngineConfig.stock_overdue=False` (CLI `--no-stock-overdue`) only measures the rule apart. Same open-line filters as level-1 demand, one shared SQL text; no age limit (pessimistic, accepted).
- **Order of the unknown reasons** (the first that holds): no table, before the first row, too old, item mismatch, other warehouse, overlap, no row. **Why:** table-level reasons first, so a count per note says what to fix first. An event without a PO line reads `unknown_item_mismatch`.
- **Max age** is measured from the table's last `day`, not per item (a change-point table has no row on a day without a movement).
- **The tool reads the engine's reading.** `stock_and_supply` returns the reading of the delayed line (same reader); without a line the stock is unknown. With the mode off its output is unchanged. `ContractData.stock` keeps its signature and is used only with the mode off.
- **Accept reason.** "Stock on hand (our estimate) and other supply cover every need before the new date." only when `stock_qty > 0`; else the stock-independent text stays.
- **Simulation identity** records `stock_mode`, `stock_max_age_days`, `stock_overdue`: a run with stock never shares a `sim_id` with one without.
- **Deviations from the review's work list:** the reader and the engine change are one commit (`step-docs-check` needs the reader reachable from an entry point); two exact-row assertions of `test_reference_impact` got the five null keys (a new column cannot leave an exact-row comparison untouched); the build's reconciliation set is 4,513 pairs (all equal; the plan said 4,582, a different pair definition, the 2,674 pairs with a snapshot row are all equal).
- **Cut (not built):** the UI line (the API carries the fields), the nightly live stock (#55, no current-stock view), the 2024 rollback, the main-warehouse fallback, the `source` column, receipts by date, demand per warehouse, a joint treatment of same-day events, safety stock.
- **Not modelled, said in the docs:** stock of sub-assemblies and finished goods (levels 2+, BOM demand), partly issued components, a receipt on as_of not yet loaded, `partial_qty` summing whole demands. All pessimistic or small.
- **Numbers withdrawn:** the 29.1% (and the 816-event with-stock rows) rest on the wrong anchor year and a 2024 rollback; only the 2025 figures of the app engine are quoted.

## 2026-11-20 — Iadi's frontend as `system/ui`, on the engine and the live data
Plans: analysis, review, implementation (`plans_2026-11-20/ui/01`–`03`, on the data machine). Owner: bring Iadi's prototype into the repo in its own folder, connect it to the engine, show the live data; keep Iadi's look.
- **Style deviation, decided by the owner.** `system/ui` keeps the prototype's green custom CSS and Inter (a font-family name only, no download). The CLAUDE.md line "standard shadcn/ui, no bespoke themed looks" still holds for `system/web`. The greys and badge colours that axe found under 4.5:1 are darkened in one block at the end of `index.css`; nothing else of the look changed.
- **One door: `/api/ui/*` on the web app.** The SPA is static files in `system/web/public/ui` (the Vite build writes there), served at `/ui` behind the session, and it calls JSON route handlers on the same origin. **Why:** the token and the user id stay server-side, and roles, scoping and the audit actor pass through the existing client; a second backend would have to repeat all of it. No Vite dev server, no proxy, no Dockerfile or compose change (`COPY . .` carries the bundle; `ui-build` is a prerequisite of `dev`, `test-e2e`, `screenshots`).
- **All handler logic in `src/lib/ui-api.ts`, behind `uiRoute`.** 401 before any agent call (the agent checks capabilities only when it gets a user id), capability pre-check, `Origin` + JSON content type on POST (server actions had this for free), strict bodies with no `actor` key (the agent writes the actor as given, so the handler builds it from the session), errors as codes (`data_unavailable`, `after_data`, `changed`, …: the lock message names the data path). A test fails when a `route.ts` under `api/ui` exports anything else than `uiRoute(...)`.
- **`as_of` is required on every data call; no fallback to today.** The default day is given once by `/api/ui/me`: the simulated day, else `min(today, last_complete_day)`. **Why:** `resolveAsOf` falls back to today, and on the live export today is after the data (422).
- **A 422 from the agent maps to `after_data` on a read and `refused` on a write.** The day is checked in the handler first (against the export date or the simulated day), so on a read the only thing left for the agent to refuse is the day.
- **The draft needs `act_on_events` and is asked on a click only.** The agent's `GET …/draft` runs the email agent and appends an audit row on every call, and has no capability check of its own. More conservative than the web page, which loads both languages with the page. No draft is offered for an `accept` proposal or a link to check by hand.
- **Tabs = the engine's planner groups** (late / confirmed / open question), not to do / waiting / resolved: nothing is sent, so "waiting for supplier" has no state behind it; a "decided" flag on the list (B3) is not built.
- **The list keeps the engine's order.** Today never re-sorts; Orders at risk sorts by the engine's `priority` number only.
- **Orders at risk reads `/api/ui/events`, not `/lines`.** The v1 read model uses `d_due` and other final-value dates.
- **Stock on screen = the API's localised trace line**, found by position (`proposal.trace[i]` starts with "stock " → `text.trace[i]`). No note → no line. The web's zod schemas now keep `supply.stock*`, `impact.summary.stock_*` and the links `total` (they were stripped).
- **Late customer lines in the detail** use the engine's one rule (hit and margin < 0, distinct customer line); the count on the live data equals `customer_lines_hit` on the events checked.
- **Not imported:** `src/confirmations/` (no API on our side until #53), `public/` (logo files, favicon), `.gitattributes` (LFS rules), the prototype backend, `.figma/`, `uv.lock`, its md files. The mock block, the hard-coded user and the dead pages were removed before the first `git add`; the files came in with `cp`, no history.
- **Cut for 28 Nov:** dark theme toggle (the CSS stays), the client-side search box, the arrival-mode switch (the routes carry `mode`, default announced), Customer deliveries and the assistant in the SPA (links to the web app), sim / demo controls (the SPA only follows the simulated day).
- **The analytics store for the live folder** is built once by `steps.shared.nightly.analytics.build_store` into a new folder outside the repo (a copy of the stock package's `contract/` plus the store); the package folder itself is not written. **Why:** without the store `/ui/meta` answers 503 and the whole web shell is down, so the links from the SPA to the web would be dead.
- **Live smoke on the test database.** The smoke starts the API on the live data folder but with the test database for users and the audit log, so its one decision row does not land in the operational log and no account file is read. The compose stack on the live folder was not started in this work; the image build was checked to carry the bundle.
- **Known limit:** the first day run after an API start takes about 9–12 s with stock on (the package is loaded then); the web gives the agent 10 s, so that first call can answer `timeout` and the retry button reads the finished run. Later days take 1–4 s. Not changed here (no agent change in this work).


**20 Nov 2026 — fixes on `feat/ui` (default day, cold start, e2e)**
- **Today's default day = the last day with items** (`/ui/events-meta.last_day_with_items`), at or before the last complete day; `/api/ui/me` uses it, never after today, the simulated day still wins. **Why:** on the live export the last complete day has 0 items and Today opened empty. It is computed in the agent (the data decides it), without running the chain: the last email day, or a later day whose predicted selection keeps a line; cached per data version. Planner scoping is not applied to it (a scoped planner may still open on a day with no item of theirs).
- **Warm-up at API start** (background thread): opens the package, builds the engine's links for every event (~9.5 s on the live package, mostly the customer-link climb) and runs the default day. Replaces the "known limit" above. `/ui/events-meta`, which waits on that build during the warm-up or after a new package, gets a 30 s limit in the web; every other call keeps 10 s. **Why:** a blanket raise would hide slow day runs.
- **e2e:** the two audit-row counts match `details.event_id` and check `entity_id = details.event_key`. They also failed on `unsupervised-build` (pre-existing); the code was right.

## 2026-11-20 — The whole app in Iadi's UI (`system/ui` is the only frontend)
Owner's decision (process log, 20 Nov): Iadi's UI becomes the whole frontend. `system/web` keeps the sign-in (Auth.js, unchanged), the `/api/ui/*` route handlers, the token handling and the retired screens' redirects; it renders no screen of its own.
- **Login, session-ended and forbidden in Iadi's look.** Plain CSS (`src/app/auth.css`, the same tokens as `system/ui`), no Tailwind / shadcn component left in `system/web`. The sign-in action is unchanged; after it the user lands on `/ui` (`safeRedirectPath` fallback `HOME = /ui`). The SPA sends an ended session to `/session-ended` (it clears the cookie first): a user deactivated after sign-in still holds a valid cookie, and `/login` would send them straight back to `/ui`.
- **Screens by role, enforced server-side.** `screensFor(user)` in `lib/ui-api.ts`: sales → Customer deliveries only; buyer, mrp_controller (and the legacy planner / controller) → Today, Orders at risk, the event detail, plus Customer deliveries with `view_customers`; Settings with `manage_users` (admin). Every `/api/ui/*` data route names its screen (`uiRoute({ screen })`, 403 before any agent call) and a guard test fails when one does not. `/api/ui/me` gives `screens`; the SPA builds its navigation from it and opens a role without Today (sales) on its own first screen. The legacy controller stays a reader (no `act_on_events`), as the agent's permission table says.
- **Customer deliveries from the engine (the review's B6).** New agent endpoint `GET /ui/customer-impact` (`api/customers.py`): the day's scoped run, every impact link that names a customer line, one row per (a, n, r), with the tightest margin, the latest new completion, the weakest link confidence and the items that reach it; late = the engine's one rule (`late_links`). Needs `view_customers`. **Why:** the v1 `/customer-deliveries` reads final-value dates (`d_due`). No change in `steps/`: grouping for display is not a pipeline step. Every date and margin is labelled "our estimate"; the page has no action (read-only for every role); sales sees which delay reaches a line but cannot open it.
- **The assistant panel on the event** calls `POST /api/ui/events/<key>/assistant` (strict body: question ≤ 500, optional what-if `{date, qty}`, language; the actor from the session). Rules or the agent's model loop exactly as the API decides (`ASSISTANT_MODE`, provider behind its interface; fake in tests). Read-only, one call per click; it needs the event screen (sales: 403).
- **Simulation band** on every screen while the API's simulation mode is on (`me.sim`): the run, range, progress and the simulated day's counts; admin and mrp_controller move the clock with a day picker (`POST /api/ui/sim/clock`, strict `{day}`, inside the run's range, one audit row by the signed-in user). The old `/simulation` page and its chart are retired.
- **Settings = users, roles, supplier assignments only** (`GET /api/ui/admin/users`, `POST /api/ui/admin/users/<id>`; both `manage_users`, Settings screen). Entries are one per line, checked in the browser, in the handler (strict zod: 8-digit accounts, buyer codes) and again by the agent. **Cut:** the thresholds form (it never saved), system status, do-not-chase list, holidays: no engine output and no planner decision.
- **Sign-out** is `POST /api/ui/sign-out` (`signOut({ redirect: false })`, same Origin and JSON checks as every POST).
- **Retired screens redirect** in the proxy (`retiredTarget`): `/` → `/ui#/`, `/orders…` → `/ui#/orders`, `/events/<key>` → `/ui#/events/<key>`, `/customers` → `/ui#/customers`, `/simulation` → `/ui#/`, `/settings…` → `/ui#/settings`; a valid `as_of` and `mode=with_slip` are kept. `ROUTE_ROLES` now holds `/ui` and `/forbidden` only.
- **Removed** (no screen left to use them): the `(app)` pages, layout and server actions; `components/*` (shadcn primitives, shell, events, lines, line detail, customers, settings, sim, table, data, providers); `/api/lines`, `/api/search`, `/api/emails`, `/api/exports`; the web libs only they used; their unit tests and e2e specs; the web dictionary areas of those screens (the web keeps a small en/it dictionary for sign-in, forbidden and the decision-reason rules; every screen's text is in `system/ui/src/i18n.ts`); `components.json`. The agent endpoints behind the removed screens (exports, demo reset, `/lines`, `/customer-deliveries`, email text) are untouched.
- **Retired with no `/ui` equivalent:** the demo panel (reset), the CSV / PDF export menu, the command palette, the PO line sheet. None shows an engine output the remaining screens lack or leads to a planner decision. Ask if the demo reset is needed for a presentation.
- **Dependencies left in `system/web/package.json`** although nothing imports them any more (Tailwind, shadcn, Recharts, TanStack, next-themes, sonner, …): removing them changes the lockfile; a separate small change.

## 2026-11-20 — Live data connected to the app's live folder (email text, item descriptions, Cyberplan, roles)
Owner's scope of 20 Nov. Build script outside the repo (`app_live_2026-11-20/build/build_live_data.py`); it writes only into the live folder, keeps `<name>.orig.<ext>` of every file it replaces, prints counts only.
- **Email text for the event page.** `contract/email_bodies` (Part B9) = every email of the mailbox parse with a text (35,607 of 35,827; 220 have none), `email_id` = the mailbox index, the key `delay_events.email_id` uses (428 of 428 event emails found). The contract manifest gets its row count. `SHOW_EMAIL_TEXT` stays `false` in the code and the compose default; the live setup turns it on at start (`make dev … SHOW_EMAIL_TEXT=true`). The SPA asks for the text only on a click ("Show the email"), read-only; the new web route `GET /api/ui/events/<key>/email-text` needs the event screen. **Why on click:** the text is personal data; it should load only when a planner wants it.
- **The full mailbox in the read model.** `emails/emails`, `email_annotations`, `email_order_links` of the live folder now come from silver's full analytics DB (35,827 / 35,825 / 21,467 rows, the same email ids); `email_llm_notes` stays the app-derived one (428). Only the v1 read model (`/ui/meta`, `/emails/{id}`, `/lines`) reads them; no SPA screen does.
- **Our stores** (`mail.duckdb` 35,827 messages, `readings.duckdb` 4,728 readings) are copied to `DATA_DIR/stores/` (the layout `stores.root` expects). The API reads no store today; they serve the CLI (`innova-agent stores info`, `simulate --source store`, link replay). **Events stay silver's 816 `delay_events`** (`source: export`) until the planned switch to `source: store` (Fri 27, after the gates).
- **Analytics store: the app-built one stays** (derived from `contract/`), not silver's tables. Evidence (counts): the same rows (po_lines 92,600, production_orders 92,771, production_components 4,309,920, prod_customer_chain 92,771) and the same `prod_due` on every chain row; silver's chain also fills the end-state lateness columns (`prod_days_late`, `prod_late7` 90,226 rows, `cust_late7_*` ~77,500, `late_suppliers` 34,315), which replay must never read; the app's chain leaves them null. Engine views read the contract through `ContractData`, which never serves `d_due` / `date_changed` / `date_pushed_out` / `days_moved`. Only the mailbox tables come from silver (above).
- **`supplier_profile` derived from the emails, our estimate.** No app builder exists, so the build script counts function words (it/en/de/fr/es) in each supplier's own emails (`supplier_to_innova`, supplier account from silver's annotations, quoted replies cut), and keeps a language when a supplier has ≥ 3 emails with a language and the top one has ≥ 60 %: 78 suppliers (it 60, en 18); the others stay unknown. The draft endpoint reports it as `supplier_language`; the SPA still starts the draft in the UI language (unchanged). **`time_terms` stays missing** (waits on #7): margin = reference slack.
- **Item descriptions.** `DATA_DIR/reference/items.parquet` (`item`, `description` = `artico.ar_descr`, else `ar_desint`; 88,906 items; 325 of the 329 delay-event items) — the item reference the v1 read model already names. The agent adds `item_descriptions` (only the codes shown) to `/ui/events`, the detail and the links (`api/items.py`, cached per file version). The SPA shows the description next to the code. Supplier names: not needed (owner).
- **Cyberplan proposal beside our estimate.** New `GET /ui/events/{key}/mrp` and `ContractData.mrp_moves(codes, as_of)`: per production order of the event's links, the latest ORDER_MOD_HIS message exported on or before as_of (B2: `EXPDATE ≤ as_of`; ties by the highest `ID`). The detail shows it in its own section: our new completion (labelled our estimate) and Cyberplan's due date, start and message day in separate columns. The engine never reads `mrp_moves`. **Why per production order:** ORDER_MOD_HIS holds move messages for production orders (`CODE` = the order code), not for PO lines.
- **Roles editable in Settings.** New `PUT /ui/admin/users/{id}/role` (admin, `manage_users`): the running model's roles only (422 otherwise), stored in the v2 names, one audit row `user.role_change {from, to}`; the caller's own role is refused (409), which also guarantees an admin always remains. Web route `POST /api/ui/admin/users/<id>/role` (strict `{role}`). The web re-reads the role on every request, so a change applies at the user's next call.
- **Customer lines on the event use the server's totals.** `/ui/events/{key}/links` carries `customer_lines_total` / `customer_lines_late` over all the event's links (the engine's `late_links` rule, as Customer deliveries counts). The caption shows them, and "lines shown: n of total" when fewer rows are drawn.
- **Simulation band:** documented only (`system/ui/README.md`): host processes with `SIM_ROOT` / `SIM_ID`; the compose stack still does not pass them (deployment change, owner).

## 2026-11-20 — Order confirmations, step 2e: fixes after the test on 35 real documents
Test on 35 real documents (19 confirmations or similar, 14 printed emails, 2 duplicates): every value read appears in the PDF text and the duplicates gave identical readings; the defects below were fixed with the fake extractor only, no real call.
- **Thousands dot in order numbers.** "9.146" was read as 146. `parse_order_ref` now joins groups of three digits after a dot (`\d{1,3}(\.\d{3})+`, not glued to letters, digits or another dot / comma) into one number, after the dates are taken out. Every earlier case is unchanged ("12.34" still gives 12).
- **Label table, normalized.** Labels and entries are compared after lower case, one kind of apostrophe (’ ‘ ` ´ → '), punctuation as spaces ("N.d’ord.cliente" = "n d'ord cliente"). Customer entries are checked first and what they match is taken out of the label before the supplier entries are checked: "Nr. Documento Esterno" is customer although "documento" is a supplier entry, while "Vs. ordine / Ns. offerta" still names both and says nothing (that old test is kept, so "customer first" does not mean "customer always wins"). A label with both "ord" and "cliente" is the customer's. Added, customer: vs ord, your p order, ordine fornitore (written by the supplier, it is Innova's order to them), documento esterno. Supplier: cod cliente, nr cliente, customer no, n d'ord, conferma, confirmation, intestatario, destinazione. Doubt: "conferma" and "destinazione" are broad words; a customer label holding them still wins through the first pass, but a new unseen label could be misread as the supplier's (it then drops a reference, and `ambiguous` / `none` go to "to check").
- **Innova codes.** `innova_code`: N + 6 digits + letter, optional 3-digit suffix, optional 4 digits before, any case, upper-cased. "-NN" / "_NN" after it (1 to 3 digits) is a drawing / revision number: dropped, `item_fix = "drawing_suffix_stripped"`. When `innova_item` is empty or drawing-suffixed, the line's evidence is searched: the one full code with the same base and a 3-digit suffix (or, with no code at all, the one code written) is used (`from_evidence`); none or more than one → nothing taken. A code in `supplier_item` still wins first ("swapped", as before).
- **Document type and usability.** `doc_type` adds `innova_purchase_order` and `email`. A document is `usable` only when it is an `order_confirmation`, has lines and its lines check is not `codes_missing`; otherwise `unusable_reason` = not_a_confirmation / no_lines / codes_missing. Lines are kept either way, to be looked at; step 3 compares only usable documents.
- **Lines check (deterministic).** The text layer of each PDF sent (`attachments.read_pdf`, pdfplumber) is searched for Innova code bases; a base that appears in no line read (Innova item, supplier item or evidence) is missing. The PDFs of one email are checked together, since the model does not say which PDF a document came from: a missing code marks every document of the reading `codes_missing` (conservative). `no_text` when a PDF sent has no readable text (a scan) and nothing is missing elsewhere; it does not make a document unusable, since the model reads scans from the image. Doubt: codes written outside the table (header, notes, a kit list) raise a false alarm unless the model put them in some evidence; that sends the document to "to check", never to "all ok", which is the safe side.
- **One retry.** With `retry_missing` (default True), a `codes_missing` reading is asked once more with the missing codes in the user text ("The document contains these Innova item codes, report a line for each: …"; the codes come from the PDFs already sent). The second reading is kept only when fewer codes are missing (`retry_kept`); a broken second answer keeps the first. `retried` is set either way; tokens of both calls are added.
- **Thousands unit.** TH, MIGL, 1000 (any case, trailing dot allowed): unit NR, quantity × 1000, unit price and amount as written, `unit_price_per_piece` = price / 1000, `unit_converted = "TH"`. `unit_price_per_piece` is None on other lines.
- **Pick-up dates are ship dates:** ritiro, pick up, pickup, pick-up (partenza was already there).
- **Prompt conf-v5:** document type rules, lines only from a table of the supplier's document (never from a sentence written by Innova), every line on every page, Innova code labels and the drawing number rule, ritiro / pick up. The "every line on every page" rule was added beyond the brief, for the long-document case.
- **Script:** stderr shows per reading the status, lines check, the NUMBER of missing codes, retried / kept, and per document the type, usable, reason, line count and lines check. Never the codes.

## 2026-11-21 — Order confirmations, step 2f: every value must be in the PDF; standing orders; scans
Re-reading 35 real documents with conf-v5: 698 values of 699 are written in the PDF; one Innova code had an invented 3-digit suffix (the PDF shows only the base and a drawing number). Prompt unchanged (`conf-v5`); the fixes are in code.
- **Raw text for both checks.** The values check and the lines check now read the raw pdfplumber text (pages joined, nothing removed; `read.pdf_text`), not the cleaned text of `attachments.read_pdf`: a value printed on a line the cleaning drops (contact, legal) cannot raise a false alarm. A broken, too long (over `MAX_PAGES`) or unreadable PDF gives no text.
- **Values check.** Per line: `innova_item`, `supplier_item`, quantity, unit price, discount, amount, date, requested date (their text as returned, not the evidence) must appear in the text, compared without whitespace and case. An Innova code that does not appear: if its base appears, the longest code of that base written in the text is used, preferring one that is also in the line's evidence (`item_fix = "not_in_pdf_base_used"`); otherwise the code becomes None (`not_in_pdf_dropped`). These two do not make the document unusable (the code is fixed or gone, and step 3 matches on what is left). Any other value that does not appear: its flag becomes `not_in_pdf` (value and text kept, to be looked at) and the document is `usable = False`, `unusable_reason = "values_not_in_pdf"`. The line lists the raw field names in `not_in_pdf`. The values check runs before the lines check, so a fixed code counts there. Doubt: a value the model sent as a JSON number ("22.5" for "22,50") is compared as text and fails: conservative (to check), not seen with conf-v4 / conf-v5 so far.
- **Standing / blanket orders.** New label kind `discard`, checked before the others: ordine aperto (also "Rif. ordine aperto", "Rif.Ordine Aperto"), open order, blanket order, ordine quadro, contratto quadro. Discarded references are dropped like the supplier's; "only_one" is judged on what is left (an unlabelled reference + a standing order + a customer code → the unlabelled one).
- **Scans are not usable.** `lines_check = "no_text"` now gives `usable = False`, `unusable_reason = "no_text"`: without text nothing can be verified. With any PDF of the email without text the values are not checked (`values_checked = False`). This reverses the 2e choice.
- **Script:** per document also the NUMBER of values not in the PDF (`not_in_pdf=N`), never the values.
- **Docs tool:** `docs/file-index.md` regenerated; it was stale since step 2e (a new test file is seen only once tracked by git, so the check passed before the commit).

## 2026-11-21 — Order confirmations, step 2g: long answers from Haiku
A real run on a 3-page confirmation of about 42 lines ended in `extractor_error` / `PdfExtractionError` with `tokens: null`; the same document had given 21 lines with 4,679 output tokens before, under `max_tokens` 8192. Most likely the model tried to write every line and was cut at `max_tokens`. Prompt unchanged (`conf-v5`).
- **The error says why.** `PdfExtractionError` carries a `reason` (`max_tokens`, `refusal`, `no_tool_use`); the reading's `error_type` is "PdfExtractionError:<reason>" (other exceptions keep the class name only). Never any text of the document or the answer. The tokens the API reports are kept on the reading also when the answer is discarded (the extractor already counted them before raising; the reader now reads them).
- **`max_tokens` 16000** (`DEFAULT_MAX_TOKENS` in `steps/shared/llm/anthropic.py`; the script and `build_pdf_extractor` use the default). Limit found: Claude Haiku 5.5 max output = **128K tokens** on the synchronous Messages API (300k only on the Message Batches API with a beta header). Source: Anthropic, Models overview, https://platform.claude.com/docs/en/about-claude/models/overview (read 21 Nov 2026). 16000 stays far below it and is the size Anthropic suggests for non-streaming calls. Doubt: a 16000-token answer takes longer; the script's `--timeout` default (120 s) may be short for it and may need raising on the next real run.
- **Shorter evidence:** at most 160 characters (was 300), in the schema description and cut in code.
- **One retry after a cut answer.** If the first call ends with `max_tokens`, it is asked once more with "The previous answer was too long. Keep evidence under 80 characters per line, and report every line." added to the user text (`retried_too_long`). A second cut, or any other error, stays `extractor_error` as before. Tokens of both calls are added. After this retry the codes retry is not done (at most two calls per reading); missing codes are still flagged `codes_missing`.
- **`lines_check = "not_checked"`** when there is no reading to check (extractor error, invalid JSON, schema error): the default of the reading and of a document. `no_text` stays only for PDFs without a text layer.
- **Script:** stderr shows `error=<error_type>` and `retried_too_long`, and the tokens also for a failed reading.

## 2026-11-23 — #62 (confirmation reader hardening) merged onto the provider layout
#62 was written against `dev`, where the confirmation reader still had its own Anthropic client (`steps/shared/llm/anthropic.py`); `unsupervised-build` had replaced that client by `HaikuProvider` behind the consent guard (19 Nov). The merge keeps one cloud path and ports #62's provider part:
- `HaikuProvider.pdf_max_tokens` default **16000** (was 8192; a ~42-line confirmation was cut). It stays a constructor setting.
- The stop reason travels as the error's `reason` (`HaikuError:max_tokens` / `:refusal` / `:no_tool_use`); the provider's `PdfExtractionError` gets the same optional `reason` (default `no_tool_use`), so fakes and the real provider report alike. `read.py` builds `error_type` from any error that carries a reason, and retries once with short evidence on a `:max_tokens` cut from either.
- The tokens of a cut or refused PDF reading stay in `last_tokens` (billed all the same), so the reading's token count adds up both calls.
- `anthropic.py` and its test stay deleted; #62's tests use `provider.FakePdfExtractor` / `PdfExtractionError` and `HaikuError`. The httpx error cases are gone: API errors arrive as `HaikuError("api:<type>[:<status>]")`.
- The try script keeps the Intake-agent path (machine lock, audit row, guard) and adds #62's per-document checks on stderr; token counts stay on stdout.
Everything else of #62 (`read.py` values and lines checks, `normalize.py`, `schema.py`, `prompt.py` conf-v5, the new tests) is taken as written.

## 2026-11-24 — Iadi's names and landing look in `system/ui`
- **Tab names as in her prototype:** "Today" is "Supplier follow-up" / "Follow-up fornitori" again (her `followup` page; the route stays `#/`). The page opens with her "Welcome back, {name}." heading and the butterfly; the sidebar shows Innova's logo (her `innova-logo-transparent.png`, the only file taken from her repo; `backend/` with its real PDF and thread stays out).
- **Landing / sign-in page** rebuilt from a photo of her latest, unpushed design (dark green, glowing arcs, butterfly, "Delivery dates won't chase themselves."), keeping the real email + password sign-in; her "demo · no password needed" line is not copied. To be replaced by her code when she pushes it.
- **Sign-out is left out of the proxy matcher:** the proxy's `auth()` wrapper re-issued the session cookie on the sign-out response, which could keep the session alive (e2e `auth.spec.ts:42` failed on `unsupervised-build` too). The handler checks session, Origin and content type itself.

## 2026-11-24 — Iadi's new front end (19 Nov) is `system/ui`, on the engine API
Owner's brief: her repo (commit 7d64510) replaces the earlier `system/ui` code; keep her code and look, connect it to our `/api/ui/*`. Branch `feat/ui-iadi-v2`.
- **Taken as is:** her `index.css`, `styles/*.css` (additions, dark, brand, changes), `ui/Icon.tsx`, `lib/text.ts`, the urgency badge / path / legend, `ConfirmDialog`, the heron and butterfly avatars, her favicon. Our CSS additions (focus ring, reduced motion, contrast, estimate and by-hand marks, banner, tables) moved to `styles/engine.css`, loaded last; her `index.css` is unchanged.
- **Her client is the seam, as an adapter.** `src/api/client.ts` keeps our `api` (the routes as they answer, types in `api/engine.ts`) and adds her functions (`listCases`, `getRisk`, `listSuppliers`) built on it by `src/api/adapt.ts` (pure, tested on hand-written engine objects). Her types (`api/types.ts`) are kept; fields the engine has no data for are optional and not drawn (contacts, email thread, stock rows, buffer, money value, start date, work centre, confirmation accuracy, reply time, 12-month history, company data). Nothing is computed that the engine decides: urgency, proposal, impact, margins and lateness are renamed and grouped only. **Why:** her pages stay hers; the engine stays the only source of numbers.
- **Her tabs to do / waiting / resolved from the decision log, no new state.** None = to do; accept or edit of a proposal that asks the supplier something = waiting (the planner sent it from their own mailbox; the answer comes as a new email, a new item); reject, or accept of an `accept` proposal = resolved. One new agent call, `GET /ui/day-decisions` (latest planner action per item of the day, the same rows and rules as the event's decision log), so the list is not one decisions call per item. This supersedes the 20 Nov choice "tabs = the engine's planner groups".
- **"Mark as sent" records `accept`; "Mark as resolved" asks, needs a reason and records `reject`.** Nothing is sent by the tool; the draft is still asked on a click only, copy / open in the mail app log the kind and the language only. An `accept` proposal gets "Accept · nothing to ask". Our accept / edit / reject box stays under the proposal for every other choice. There is no "reopen" (the log is append-only; a later decision of the day wins). Her "are you sure" dialog keeps its rule (urgent and medium warn with the customer lines still late) and gets a reason field; her dialog moved the focus back to Cancel on every re-render (typing a space pressed Cancel): fixed to focus once.
- **A case opens beside the list, on the route `#/events/<key>`** (her layout; the old separate detail page is gone). The detail keeps every engine part of the earlier page: facts with "our estimate", the stock line as the API words it, the email text on click (switch on), the impact as her tree (one column per production order with its own customer lines, not her one-customer-per-order pairing), the ERP tables, links in steps of 100 with "n of total", the server's customer-line counts, Cyberplan's proposal in its own columns beside our estimate, the draft, decisions and the log.
- **The assistant is her heron panel, on the opened case only**, wired to `POST /api/ui/events/<key>/assistant` (why, which customers, what-if date and quantity, free question). No general chat: there is no backend for one, and an element without engine output is not shown. Her avatar picker lived in the bell menu and goes with it (the heron stays).
- **Orders at risk** is her page on the day's engine items (`/api/ui/events`): sources "Supplier email" / "Risk model" (her confirmation / ERP sources have no data), engine priority order by default, "customer lines late" in place of her money "at stake", a row opens its case. **Supplier analysis** is her leaderboard and drawer on `GET /ui/suppliers` (from the supplier-analysis work in progress, copied into this branch with its test): score = on-time share (≤ 7 days after `d_original`) with at least 5 received lines, unscored suppliers last and off the podium; the drawer shows the reason, the items supplied most and the day's delays of the supplier (each opens its case). New screen `suppliers` for the planner roles (not sales), enforced like every data route.
- **Hidden in the live app (no backend, or no engine output / planner decision):** order confirmations and their ledger (#53 not built), the notifications bell, Time pass and Reset demo, the scripted assistant answers, the live summary, the call-the-supplier dialog (no contacts). **Her mock mode is not ported:** her mock data carries order-code-shaped examples the real-data guard blocks, it writes demo state to browser storage, and a mock answer must never show in live mode; she keeps it in her repo for her demos.
- **Text size and theme are kept in the browser** (`src/api/prefs.ts`, two fixed keys, the one file the storage lint allows): viewer settings, never API data.
- **Sign-in in her LoginScreen look** (the glowing butterfly SVG, the arcs, her rotating lines) with the real email + password form; her one-click "Log in" as a made-up planner and "no password needed" are not copied.
- **No new dependency** in `system/ui`: her `package.json` needs nothing ours lacks.
- **Sign-out waits for the calls still running** (`client.ts`, bounded by the 15 s call limit): every answer that passes the web's proxy renews the session cookie, and on her Settings screen a list answer landing after the sign-out's deletion signed the admin back in (e2e `auth.spec.ts`). Same cause as the 24 Nov proxy note; this closes it on the SPA side.
- **Contrast:** her new parts below 4.5:1 on white (small greys, the red and amber badges, the ERP table heads, the tree's labels) are darkened in `styles/engine.css` for the light theme only; axe finds no WCAG A/AA violation on any screen (e2e). Under reduced motion her floating heron stands still.

## 2026-11-23 — Confirmation bridge: from the reading to the confirmation check (branch `feat/confirmation-bridge`, from `unsupervised-build`)
New module `steps/s03_po_line/confirmation_bridge.py`, `check_reading(reading, po_source, *, ship_days, sender_accounts, cfg)`: one `DocumentCheck` per document (checked / to_check / not_confirmation). Nothing of the check, the verify step, the linking, the arrival rule or the provider is changed: they are reused.
- **What is reused.** The comparison is `confirmation_check.check_confirmation`, unchanged. Orders come from a `PoSource`; the app's (`ContractPoSource`) is built on `link.PackageIndex.by_order` (every series of `(a, n)`), with the price read by line key from the contract's `po_lines.price` (PackageIndex's `PoLine` has no price). The delivery date is `s04_new_date.arrival.arrival_date` with an `EngineConfig(ship_days, workdays, arrival="announced")`: the same ship-to-arrival rule as the delays, never a literal; the script's default is `EngineConfig().ship_days`.
- **Not compared.** A document not usable is never compared: `not_a_confirmation` → `not_confirmation`; every other reason (`codes_missing`, `values_not_in_pdf`, `no_text`, `no_lines`) → `to_check` with that reason. An order number the reader did not choose (`ambiguous` / `none`) → `to_check`, `po_ref_unclear`.
- **Finding the order.** Number and series from `order_ref` (series compared upper/trim; written without a series = every series of the number). Years: the year written with the reference, else the year of its date (that year only); else the document date's year and the year before, together; else any year. With the sender's accounts known, only that supplier's orders. No order → `po_lines=None` (the check reports "PO not found"). More than one order → `to_check`, `po_ambiguous`. One addition to the brief: orders found but none of the sender's supplier → `to_check`, `po_other_supplier` instead of "PO not found" (the order exists; it may come from a forwarder or a wrong account, a person decides).
- **Lines.** Innova item, supplier item, quantity (TH already × 1000 by the reader), unit price per piece when the reader converted a thousands unit, discount %, line amount; a value whose flag is not `ok` is None (not checked). `date_kind` unknown is taken as a delivery date (no ship days added); `requested_date` is not passed (the check has no field for it).
- **`text_verified=True`.** The reader already checked that every value it kept is written in the PDF text; a document where one is not is not usable and never reaches the check.
- **ERP Parquet source (manual test only).** `movord_clean.parquet` + `testord_clean.parquet`, `mo_tipork = 'O'`: a = `mo_anno`, s = upper(trim(`mo_serie`)), n = `mo_numord`, r = `mo_riga`, item = `mo_codart`, qty = `mo_quant`, price = `mo_prezzo`, discount = cascade of `mo_scont1..6`, d_original = `mo_datconsor`, supplier_item_code = `mo_codarfo`, supplier = header `td_conto`, joined on (`td_tipork`, `td_anno`, `td_serie`, `td_numord`) — the header key names follow the ERP's `td_` convention and are an assumption: a different name fails loudly at load. Values are read as text and converted with the check's own `to_float` / `parse_date`. `line_value` is not filled (see `PoConfirmLine`).
- **Discounts: not verified.** The brief asked to verify on the tests' synthetic ERP Parquet files whether `mo_scont1..6` are percentages or fractions; the repo has no such files (no fixture, no generator), and files made for the test would only prove the assumption they were made with. Chosen: percentages (10 = 10%), as the check uses them, combined in cascade into one percentage (10 then 5 → 14.5). The manual script prints on stderr, as counts only, how many ERP lines with a discount are rebuilt into `mo_valoremm` by the percent reading, by the fraction reading, by both or by neither: the first run on the real export settles it.
- **Many PO lines, one confirmation line.** Two PO lines of one item (30 + 30) confirmed as one line of 60 give a `quantity` mismatch on the first and a `missing_line` on the second: the check sums several deliveries of ONE PO line, not several PO lines into one. Left as the check decides (not changed here); worth a rule in the check if it happens on real confirmations.
- **Script.** `--check --erp-parquet FOLDER` (needs `--out`): stdout per document status, reason, verdict, severity and the KINDS of the differences; stderr counts; the full result with values (order found, PO value, confirmed value, days late) goes to `<out>.check.json` next to `--out`, outside the repo. The brief asked for the values on stdout; since #52 the script keeps values off stdout (only `--out`), so the values go to the file. The ERP folder passes the same machine lock as the PDFs.
- **Docs tool.** `steps.s03_po_line.confirmation_bridge` added to the "Order confirmations (not wired yet)" entry point of `scripts/step_docs.py`, as was done for the reader.


## 2026-11-23 — Confirmation bridge: fixes after the first real run (19 confirmations)
- **A reference without a series means the blank series.** In the ERP the series are only "" and "C", and suppliers write "/C" when it is C; two references without a series ("406"-like) matched both a blank-series and a C order and came out `po_ambiguous`, while the blank one was right both times. Now, with no series written, only the blank-series orders count; when none exists for that number and those years, the one order of another series is used with the note `series_assumed` (more than one → `po_ambiguous` as before). A written series ("473/C") is unchanged.
- **One confirmed line against one PO line.** A PO with one descriptive line (item "D") and a confirmation with one line carrying only the supplier's code gave `extra_line` + `missing_line` instead of comparing the quantity. Before the check, when exactly one confirmed line has a code (Innova or supplier) and the PO has exactly one line, and the codes differ, the confirmed line takes the PO item (note `paired_single_line`, also as a sentence in the result's notes). Lines without any code (charges) do not count. **Narrowed against the brief:** when BOTH codes have the Innova shape (N + 6 digits + letter) and differ, the lines are not paired: that is a real wrong item, and pairing would hide it (the existing "wrong item" case showed it).
- **Dates written with a time.** "18/11/2024 00:00:00" was marked `not_in_pdf`: pdfplumber puts the date and the time apart. In the reader's values check, a date field (`date_text`, `requested_date_text`) is in the PDF when its text is, or when its DATE is written in full in the text (`dates_in_text`: the `NUMERIC` and `ISO` matches of `steps/shared/dates.py` read with `explicit_dates`). Only full dates (with a year) count: a day and month alone ("18/11") do not prove a date, since they fit any year. The other fields keep the text comparison.
- **Script:** `<out>.check.json` shows the bridge's notes (`bridge_notes`) next to the check's notes.


## 2026-11-23 — Confirmation bridge: the same order number in two years
Innova's order numbers restart every year, so with no year written (the bridge then looks at the document's year and the year before) the same number is often found twice: on the real run, two numbers were in both 2024 and 2025 and came out `po_ambiguous`, although the confirmed items were on one order only.
- When more than one candidate order is left after the series rule (another year, or several non-blank series), each order counts the confirmed lines that name one of its items: the Innova code (also by its base N + 6 digits + letter) or the supplier's code equal to the PO line's `supplier_item_code` (ERP source only; the contract has none). The one order with the highest count, at least 1, is used (note `order_by_items`).
- A tie at that count: the only tied order of the document's year (note `order_by_document_year`). All at 0, or a tie with no single order of the document's year: `po_ambiguous` as before.
- One candidate, or a written series that leaves one order: unchanged. A choice among non-blank series also carries `series_assumed`.
- Changed expectation: the existing case "the same number in two years, same items" was `po_ambiguous`; it now takes the order of the document's year.

## 2026-11-24 — Confirmation check: follow-ups to the bridge review (#65)
- **Several PO lines of one item confirmed as one line** (Jacopo's question 1): after the exact-quantity pairs, one confirmed line left against several PO lines of its item is one pair with their sum (`_merged_po_line`): quantities and stated values summed, the earliest `d_original` (the first need), the price and discount only when every line has the same one (else the price is "not checked", with a note). Mismatches name every PO line. Why: "10 + 36 confirmed as 40" was a quantity mismatch plus a missing line; it is now one quantity mismatch (short by 6), and 46 is matched with a note.
- **Date tolerance** (question 2): `ConfirmationConfig.date_tolerance_days`, default 0 (off: every late day is a mismatch, as before). Late within it = an `info` check and a note. Innova sets the value. Not switched on: the 3 approved confirmations that differ by exactly 3 days (= `ship_days`) first need their cause found (a delivery date read as a ship date, or a PO date that is a dispatch date); a tolerance would hide that.
- **Bridge refuses unverified values:** a usable document with `values_checked == False` goes to `to_check` (`values_not_checked`), because the bridge tells the check `text_verified=True`. Today the reader never produces one; this guards other sources.
- **`ContractPoSource` looks orders up by number** (`by_number`) instead of scanning every order per document: needed before the bridge runs nightly; same results.

## 2026-11-24 — Confirmations: nightly step, own store and the Confirmations list (#53, overnight)
Taken without asking (overnight mode); the most conservative option each time.
- **Where the readings come from.** The nightly makes no LLM call and `extract.read_pdfs` stays off. Nothing on the data machine stores the PDF reader's output today (the reader writes only the try script's `--out` file), so the step reads the readings from our own store, `<stores.root>/confirmations.duckdb` (`confirmation_readings`, insert-only, one per email, model and prompt), filled by `innova-agent confirmations import-reading` (a reader file + the mail store's email id) and later by the reader itself. "Confirmation emails" without a stored reading are only counted (the v3 reading's `event_type = order_confirmation`, with `confirmations.reading_key`): they wait for the reader, never guessed from the v3 lines (their values were not checked against the PDF, and the bridge refuses such documents).
- **Own store, per domain.** A new store next to mail / readings / catalog, schema by numbered additive migration (`steps/s03_po_line/migrations/confirmations`), never an original and never the package: the package is rebuilt every night, the checks accumulate. `stores info --store confirmations` shows it.
- **Idempotent and versioned.** Checks are keyed by (email, model, prompt, document, `CHECK_VERSION`); a rerun skips a checked reading, first write wins. When the check's or the bridge's rules change, `CHECK_VERSION` is bumped and the next night checks again beside the old rows (insert-only; the list reads the current version).
- **Replay.** Only emails sent on or before `as_of` (the Rome send date, as the events step and the store reader: "known by the end of the day"), both in the step and in the API; a confirmation is never matched to PO lines ordered after its email (`KnownBy`). The PO values compared are the night's package (quantity, price, `d_original`): a check stored tonight for an older email uses tonight's PO values. Jacopo's "ERP final quantities" question on #65 stays open; nothing changed in the check.
- **Sender accounts not passed.** The step does not know the email's supplier accounts (no sender map here), so every supplier's order of the number counts and the bridge's choice by items applies. Conservative in the sense that it never hides a mismatch; it may show `po_ambiguous` more often.
- **Failed readings are shown.** A reading that failed or holds no document is one `to_check` row (`reading_<status>` / `no_documents`), so a planner sees it.
- **Sections.** From the check's verdict only: mismatch → Mismatched (a PO not found is a mismatch with field `po`, as the check says), matched → Matched, anything not compared or `not_checked` → To check; documents that are not confirmations are counted, not listed. Severity is passed through; no new rule.
- **API.** `GET /ui/confirmations?as_of` reads `CONFIRMATIONS_STORE` read-only under the machine lock: the rows carry a `synthetic` mark (imported readings are real), an empty store counts as nothing to protect. Unset = empty list with `available: false` (the page says the check is not set up). Scoped buyers see only rows whose supplier is assigned to them; a row without an order found has no supplier and is hidden from them.
- **Screen.** A new screen `confirmations` for the planner roles (not sales), so `/api/ui/me.screens` and the screen tests changed. The page is in Iadi's look (her tabs, metric tiles and table classes), no new CSS. No actions on the page yet: the planner's decision on a confirmation (accept / ask the supplier) is a later step.
- **E2E.** `innova-agent confirmations seed-synthetic` builds a store on the synthetic package through the real step (one order as ordered, quantity / price / date / item off, an unclear order number, a non-confirmation); global-setup recreates it in `system/agent/var/e2e/` (git-ignored) and the agent of the e2e run gets `CONFIRMATIONS_STORE`.
- **Not changed:** the check's rules, `date_tolerance_days` (0), the bridge, the reader, the prompts.
