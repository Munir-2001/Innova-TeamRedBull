# Overnight report: unsupervised build, 17 Nov 2026

Branch `unsupervised-build`, built on `origin/dev` (725ab61). 35 code commits up to `ee1cdb2`, plus the docs commit of T20. **Nothing pushed, nothing merged.** No LLM ran, no email was sent, nothing under `DATA_DIR` was written. The previous report (27 Oct) is in `archive/docs/overnight-report.md`.

## Final checks

- Agent: **2,437** pytest tests pass (2,420 before B1–B3), 1 skipped. Web: **408** vitest tests pass (404 before). Lint (ruff, mypy, ESLint, tsc), step docs, trace doc and the real-data guard are green.
- Engine **PARITY** (`announced` and `risk`) after every integration.
- Live link replay (counts only): **1,136 events, 716 on silver's PO line**, unchanged by tonight's changes. T01 adds one comparison row (`item`: 562 of 754 joined rows agree).
- **Playwright not run:** no browser on this machine and no network to download one.

## Tasks

| Task | Status | Commits | What |
|---|---|---|---|
| T01 | Done | `f25baf4` | Order-level events carry their PO line's item (#49) |
| T02 | Held | `9bca00e` (note only) | Shared domains + empty sender key. The empty-key half moves the replay's builder counts (141 emails without a sender key; no event changes). Left for the owner |
| T02a | Done | `bee8b2e` | The shared-domain half: `sender.shared_domains`, default empty. Replay identical |
| T03 | Done | `4c867ac` | Rule links without regex stalls; package years and item fixes computed once. Same links; replay 120 s → 18 s |
| T04 | Done | `704f817` | Decisions and draft uses posted with `event_key`; a stale page gets 409 and logs nothing |
| T05 | Done | `d6ad753` | Own-PDF text into the builder; `explicit_pdf` written as `explicit` (B13) |
| T06 | Done | `0dfdeb8` `8d7613f` `ec333a7` `7e8c498` | #59 follow-ups: date pattern, terms pages, `num_ctx` 6,144 / 16,384, old-store test |
| T07 | Done | `40b3cc5` | Fake provider refused on real data; a provider that is down fails the night |
| T08 | Done | `4a86c3a` | One nightly at a time (lock); the default day is today in Rome |
| T09 | Done | `4a55d6b` | `export_date` follows the data; `data_through`, last complete day in Today |
| T10 | Done | `1edd44b` | Store core (additive migrations), run catalog, originals registry |
| T11 | Done | `6bb2dab` | Readings store keyed by provider, model and prompt; originals CLI |
| T12 | Done | `b2ec3fe` `70df7a2` `a768c17` | S8: mail store without addresses; store-backed events reader |
| T13 | Done | `f0a8e5d` | `innova-agent readings-import` (`make readings-import`), tested on stand-ins |
| Wiring | Done | `48ec693` `ab25992` `df72142` `fb5916f` | Stores wired into the nightly, all off by default; a default night is unchanged byte for byte |
| T14 | Done | `85ecf14` `6aa592e` | `simulate` and `sim-compare`: deterministic, resumable day files |
| T15 | Done | `d9bcac7` `ac85850` `ee1cdb2` | Simulation in the app: clock as audit row, band, `/simulation` page. Off unless `SIM_ROOT` and `SIM_ID` are set |
| T16 | Done | `57ebc33` `861005e` | Today: Late / Confirmed / Open question, counters and filter |
| T17 | Done | `faca323` | Cloud consent guard; `HaikuProvider` with a stub client (no call made) |
| T18 | Done | `a6570fb` | `BaseAgent`, provider factory, Analysis agent; assistant unchanged while the new settings are empty |
| T19 | Done | `ea3bb41` `f26b19e` `1def889` | Order-confirmation check ported (not wired), `confirmation-check` command |
| T20 | Done | `aa5c3ab` | Docs for PDFs after #46, `email-pipeline-note.md` §6–§8, `CONTRIBUTING.md` rule (#17), this report |
| B1 | Done | `b403f66` | One `agent_run` audit row per assistant answer (names, counts, trace hashes, `sim_id`; no text); the answer survives a database that is down (#52) |
| B2 | Done | `397d70e` | Email agent around the draft tool (`AGENT_EMAIL_PROVIDER`, template fallback); same drafts while empty; one `agent_run` row per generated draft (#52) |
| B3 | Done | `d2d52b2` | Event page: "Recorded in simulation …" (it/en) on simulated decisions; `events-meta.sim_id` (#51) |
| B4 | Done | this commit | Contract, decisions, progress and this report for B1–B3 |

## Decisions and assumptions

All in [`docs/reference/decisions.md`](reference/decisions.md), entries dated 2026-11-17:
- Order-level events carry the PO line's item (T01).
- Shared sender domains and the empty sender key: held back (T02); shared domains taken (T02a).
- Own-PDF text in the builder; `explicit_pdf` written as `explicit` (T05).
- Rule links: whitespace collapsed, years and item fixes computed once (T03).
- Side lanes: Today groups, confirmation check, simulation, cloud guard (T14, T16–T19).
- Decisions posted with `event_key`; 409 on a stale page (T04).
- #59 follow-ups (T06). Fake provider refused; provider down fails the step (T07).
- One nightly at a time; Rome date (T08). `export_date` follows the data (T09).
- Storage foundations, S8, readings import (T10–T13); the nightly wired to the stores, off by default.
- Simulation mode in the app (T15).
- Agent audit rows, Email agent, simulated decisions on the event page (B1–B3).

Progress notes: [`docs/reference/progress.md`](reference/progress.md), "Overnight build (17 Nov 2026)".

## Problems

- **Playwright not run** (no browser, no network). Vitest and API tests cover the new paths (409, groups, simulation band).
- **T02 empty-key half held**: it changes builder counts on the live replay, so it needs the owner's choice.
- `follow-one-email.md` is generated by `make trace` and has no PDF step, so it was not edited by hand.
- Not done (deployment changes): the `SIM_ROOT` mount in Docker compose, `.env.example` entries for the new settings.

## What to check in the morning

1. Review the branch: `git log --oneline origin/dev..unsupervised-build`.
2. Run the browser tests: `cd system/web && pnpm exec playwright install chromium`, then `make test-e2e`.
3. Decide the T02 empty-key half. Patch: `~/Downloads/Innova_Work/unsupervised_2026-11-17/t02-shared-domains-empty-key.patch` (code and tests only).
4. Add the new settings to `.env.example`: `ANTHROPIC_API_KEY`, `HAIKU_MODEL`, `AGENT_*_PROVIDER`, `CLOUD_LLM_CONSENT`, `CLOUD_LLM_AGENTS`, `SIM_ROOT`, `SIM_ID`. All off or empty by default.
5. On the data machine: register the real originals (`innova-agent originals register`), then `make readings-import` with `DRY_RUN=1` first (`docs/reference/nightly.md` §3b).
6. Open a PR from `unsupervised-build` to `dev`.
7. B1–B2: every assistant answer and every draft fetch now writes an `agent_run` row (the event page fetches both draft languages: two rows per view). Check that volume is acceptable; an error escaping the model loop now gives the rules answer instead of a 500.

## GitHub issues

| # | Moved tonight | Still open |
|---|---|---|
| #49 | T01, T02a, T03, T04, T05, T07, T08, T09, T12, T13 | T02 empty-key half; the real import; `source: store`; three unattended nights |
| #50 | T10, T11, store wiring (off by default) | `links` store, backups, retention, a real night on the stores, audit-5 owner decisions |
| #51 | T14, T15, B3 | The full 2025 run on live data; compare view |
| #52 | T17, T18, B1, B2 | Any real call; Intake agent; evals on live events |
| #53 | T19 (port and command, not wired) | Prompt mode, PO adapter (is `price` net?), live run, UI list. Tell Jacopo |
| #54 | T16, T15 band | Confirmations list and event page, after the planner session (Fri 20) and #53 |
| #55 | T09 | Private export config; request to Innova IT |
| #59 | T06 (items 1, 2, 5, 7), T05 (item 3) | Item 6 (Ollama run), item 8 (Stefan's answer). Tell Stefan |
| #17 | Rule in `CONTRIBUTING.md` | `CLAUDE.md` lines (owner); `docs/evidence/` needs #14 |
| #19 | Nothing | Status text and posting (a GitHub write) |
| #4 | Nothing (PDFs stay off) | Evaluation run with v3 and v3pdf, Mon 23 Nov |
