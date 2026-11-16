# Innova Supplier Follow-up — spec (v1, 26 Oct 2026)

## 1. Context
- Data already exists (built in a separate pipeline, Python + DuckDB): ERP export 2024–2025 (orders, order lines, warehouse documents), ~36k planning-team emails parsed, emails linked to PO lines (rules), a local-LLM annotation per supplier email (event_type, reason_category, reason_summary, new_delivery_date, order_numbers, item_codes, affects_delivery, confidence), an XGBoost late-risk score per PO line, and a chain PO line → production order → customer order.
- Read the data dictionary in `docs/reference/data-dictionary.md` (copy from the project) before touching data. Key tables in `innova_analytics.duckdb`: `po_lines`, `production_components`, `prod_customer_chain`, `emails`, `email_annotations`, `email_order_links`; `emails/email_llm_notes.duckdb`: `email_llm_notes`; `model/predictions_*.parquet`.
- Innova's requirements: planners used to type confirmation/shipping data by hand; they do NOT want MRP dates changed; they want suppliers pushed (expedite, reminders when no reply) and one place showing pending emails, waiting-on-supplier, waiting-on-us, orders at risk.

## 2. Core domain
PO line state (computed, as_of-aware):
`ordered → awaiting_confirmation → confirmed_on_time | confirmed_late → at_risk → overdue → shipped → received` (+ `cancelled`).

Thread state: `waiting_on_supplier(since)`, `waiting_on_innova(since)`, `closed`.

Supplier promise history: every date from ERP confirmation or extracted from email, with source and timestamp.

Risk: model score + rule reasons (promise later than need date, revised promise already slipped, no confirmation, overdue, supplier history).

Triggers (each a pure function `(line, thread, supplier, as_of, config) -> Trigger | None`, thresholds in config, unit-tested):
1. `no_confirmation`: PO sent, no confirmation after N working days (default 3).
2. `promise_after_need`: supplier promise > need date → expedite request (ask for need date, partial shipment).
3. `no_reply`: Innova asked, no supplier reply after N working days (default 2) → reminder 1, reminder 2, then escalate_to_planner.
4. `need_date_near`: need date within N working days (default 5), no shipping notice.
5. `high_risk_confirmed`: risk score above threshold although confirmed on time → soft check-in.
6. `overdue_no_news`: past promise/need date, no email for N days.

Guards: one open follow-up per thread/PO line; max follow-ups per supplier per week; skip suppliers on a do-not-chase list (e.g. intermediaries/agents); respect supplier closures; no follow-up on lines already shipped.

Drafting: template per trigger (IT and EN), filled with PO, line, item, qty, need date, last promise, last message reference. LLM may only rephrase within the template and pick the language of the thread. Output is a draft; planner approves/edits/rejects. Sending in v1 = mark as sent + export .eml (replay) or send via SMTP/Gmail API (live, behind feature flag, off by default).

## 3. Screens
1. **Today** (home): counts and lists — follow-ups to approve, waiting on supplier (oldest first), waiting on us, at-risk lines, overdue.
2. **Orders at risk**: table of open PO lines: supplier, item, qty, need date, promise, gap days, state, risk score + top reasons, affected production/customer orders, last email summary; filters by planner, supplier, horizon.
3. **PO line detail**: timeline merging ERP events and emails (LLM summary, link confidence), promise history chart, affected downstream orders, follow-up history, buttons: draft follow-up, snooze, mark do-not-chase.
4. **Follow-up queue**: drafts with trigger, preview, edit, approve, reject (with reason); sent log.
5. **Inbox (waiting on us)**: supplier emails needing an Innova answer (questions, proposals), linked PO, suggested reply draft.
6. **Suppliers**: scorecard — confirmation lag, reply time, warning lead, revised-promise reliability, late rate, reasons mix; supplier detail with open lines.
7. **Settings/admin**: trigger thresholds, do-not-chase list, holiday calendars, users/roles, LLM/model status, data import status.

Global: `as_of` date picker in the header (replay mode badge when not today); Italian/English UI toggle (EN first).

## 4. Data flow
- `import` job: read DuckDB/Parquet from `DATA_DIR` → upsert reference tables in Postgres (PO lines, suppliers, emails metadata, links, LLM notes, scores). Idempotent, logged.
- `engine` job (per as_of): compute states, promises, risks, triggers → follow-up candidates → drafts (LLM) → Postgres.
- Live mode later: mail poller (IMAP or Gmail API) → parse → link → LLM extract → engine incremental; daily ERP open-orders export → import.

## 5. API (agent service, OpenAPI documented)
`GET /lines?as_of&filters`, `GET /lines/{id}`, `GET /lines/{id}/timeline`, `GET /suppliers`, `GET /suppliers/{id}`, `GET /followups?status`, `POST /followups/{id}/approve|reject|edit`, `GET /inbox`, `POST /engine/run?as_of`, `GET /kpis?as_of`, `GET /health` (DB, Ollama, last import).

## 6. Phases
Each ends with `make test` green + a short demo note in `docs/reference/progress.md`.

- **Phase 0 — skeleton**: monorepo, compose, Postgres + Alembic, FastAPI health, Next.js with auth and empty layout, test fixture generator (20 suppliers, 500 PO lines, 2,000 emails, realistic Italian/English snippets), `make dev` works.
- **Phase 1 — read-only replay**: import from DATA_DIR (or the test fixtures), Orders at risk + PO line detail + Suppliers screens, as_of picker. Acceptance: for 3 chosen dates the at-risk list matches a SQL reference query.
- **Phase 2 — state + trigger engine**: deterministic states and triggers with unit tests (table-driven cases for every trigger and guard), Today screen. Acceptance: backtest report over 2025 — how many later-late lines got a trigger and how many days before need date.
- **Phase 3 — drafts + approvals**: templates, LLM rephrase via Ollama with JSON/schema output and timeouts, follow-up queue, audit log, .eml export. Acceptance: drafts never alter PO/item/qty/dates (tested), approval flow end-to-end in Playwright.
- **Phase 4 — waiting-on-us inbox + KPIs**: inbox screen, supplier KPIs, CSV export.
- **Phase 5 — live connectors (feature-flagged)**: mail poller and sender, daily ERP import; dry-run mode by default.

## 7. Non-functional
- Performance: lists < 1 s for 20k open lines; engine run for one as_of < 2 min.
- Reliability: jobs idempotent and resumable; LLM failures fall back to plain template.
- Security: role checks on every route, secrets in `.env` (not committed), audit log immutable.
- Observability: structured logs without personal data; job table with status/duration.

## 8. Out of scope v1
ERP write-back, automatic sending, billing, cloud deployment, mobile app.
