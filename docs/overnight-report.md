# Overnight report — autonomous run, 27 Oct 2026

Branches, each built on the previous one: `phase-1` → `phase-2` → `phase-3` → `phase-4`, ending at `b51c451`. `main` = the baseline plus the autonomous-mode rules. **Nothing pushed.**

`make test` on `phase-4`: lint and types clean · pytest **257** passed (96 % coverage, including the real-data gates) · Vitest **165** · Playwright **19**.

| Phase | Status | Gate |
|---|---|---|
| 1 Read-only replay on real data | **Done** | ✓ counts 3,332 / 3,146 / 3,026 · at-risk = independent SQL (3 dates) · no facts after as_of · lists < 1 s · impact coverage 57.1 % prod / 52.2 % cust (plan ≈ 63 / 57, reported, not tuned) |
| 2 State + trigger engine | **Done** | ✓ trigger and guard tests (table-driven) · backtest Apr–Dec 2025 runs end to end (22 s) |
| 3 Drafts + approvals (no sending) | **Done** | ✓ Playwright edit → approve → audit entry · facts-check tests · app DB role cannot change the audit log |
| 4 Inbox + KPIs | **Done except item 15** | ✓ KPIs = independent SQL for the top 3 suppliers · Lighthouse a11y **100** on Today, Orders and Follow-ups, light and dark |

## Numbers on the real data (as_of 2025-06-30)
- **Import:** 92,600 PO lines · 516 suppliers · 31,140 scores (idempotent).
- **Open lines:** 4,054. **At risk:** 3,527 (87 %; see below). **Customer deliveries depending on at-risk lines:** 1,475.
- **Engine queue:** 506 follow-ups to approve.
- **Backtest (Apr–Dec 2025):**
  - 18,027 follow-ups (95 per working day)
  - recall 21.2 % of later-late lines
  - median first follow-up 1 wd *after* the need date
  - noise 59.1 % (`docs/backtest-2025.md`)

## Decisions and assumptions
All of these are in `docs/decisions.md`. The main ones:
- **Screens read DuckDB directly**, read-only and as of the date. `make import` loads only reference data into Postgres; no email text or names go to Postgres.
- **The real `emails.parquet` is the raw mailbox parse** (`i`, `date`, `from_`, `to`) and is mapped to canonical names in one place.
- **Model scores are keyed on (a, s, n, r).**
- **The old impact join never matched on real data** (two production-order code formats); this is fixed.
- **Send = approve:** marks the follow-up sent and exports an `.eml` to `services/agent/var/outbox`. No mail code exists.
- **The API and worker use the DB role `innova_app`** (audit log: SELECT and INSERT only). `APP_DB_PASSWORD` was added to `.env`.
- **`.env` `DATA_DIR`** now points at `~/Downloads/Innova_Work` (read-only mount).
- **Packages added:** `geist` (fonts, earlier), `lighthouse` (dev only).

## Problems and open points
1. **Italian/English UI toggle (item 15): not done.** Every UI string must go through one dictionary; this was too large to do safely in this run. Next step.
2. **"At risk" covers 87 % of open lines** under the documented rule. It matches the independent SQL, so it is not a bug, but the list is too broad to steer the day. Review the horizon and score thresholds with the planners. Not tuned.
3. **Backtest:** recall is low and follow-ups come late. The weekly cap per supplier (3) blocks most chasing on the worst suppliers, which have hundreds of late lines, and Innova's own real chasers count toward the cap. To decide: a cap per supplier vs grouped chasers per supplier, and earlier triggers.
4. **Impact v1 over-links on large production orders.** One customer line shows 215 at-risk PO lines, because the item + date-window link is made at the production-order header. Needs pegging or a BOM source, or a tighter window.
5. **Planner field:** still an open question for Innova. `planner_assignment` is empty, so the filter is hidden; per planner-day backtest numbers are not possible yet.
6. **`docs/` is git-ignored** (a rule present before the run). These reports and `decisions.md` are local only. Remove that line from `.gitignore` if you want them in the repo.
7. **The Settings system-status card still probes Ollama** with a GET to `/api/tags`, a metadata call, not generation. No generation call was made all night.

## To run in the morning
1. **Real-LLM drafting check (GPU free):**
   ```bash
   ollama pull qwen2.5:14b
   LLM_PROVIDER=ollama make replay AS_OF=2025-07-01
   ```
   Then check the `engine.run` audit details (`drafts.llm` vs `drafts.template`) and read a few drafts at /followups.
2. **Re-import the final LLM notes** when the batch finishes: replace `emails/email_llm_notes.parquet` in `~/Downloads/Innova_Work`, then `make dev` (the app reloads data automatically) and `make test`. Note: `results/llm_reason_mix_change_emails.csv` will then drift; that is expected.
3. **Look at the real-data screenshots** in `docs/screenshots/real/` (git-ignored).
4. **Decide** on open points 2–5 above. Then I can start item 15, the IT/EN toggle.
5. **When happy:** review the branches. Merging and pushing are yours; nothing was pushed.

Useful commands: `make import` · `make replay AS_OF=YYYY-MM-DD` · `make backtest` · Lighthouse: `cd apps/web && LH_EMAIL=… LH_PASSWORD=… node scripts/lighthouse-a11y.mjs`.
