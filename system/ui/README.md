# system/ui — Iadi's front end, connected to the engine

Iadi's front end (her repo, 19 Nov 2026: stylesheets, components, pages) on the engine's API, served by the web app at **`/ui`** behind the same login. It is the **only frontend**: `system/web` keeps the sign-in (in her LoginScreen look), the `/api/ui/*` handlers and the redirects of the retired screens.

Screens, all on the engine's output: **Supplier follow-up** (her inbox tabs with the case opened beside the list, the impact tree, the draft, the decisions and the **assistant** heron on the case), **Orders at risk**, **Supplier analysis** (her leaderboard and profile drawer), **Confirmations** (order confirmations checked against the PO by the nightly: Mismatched / To check / Matched), **Customer deliveries** (read-only), **Settings** (admin: users, roles, supplier assignments), and the **simulation band** while the API's simulation mode is on.

| Role | Screens (decided by the server: `/api/ui/me.screens`, enforced on every data route) |
|---|---|
| sales | Customer deliveries only, read-only |
| buyer, mrp_controller (legacy planner) | Supplier follow-up, Orders at risk, Supplier analysis, Confirmations, Customer deliveries |
| legacy controller | the same screens, read-only (no `act_on_events`) |
| admin | all of the above, plus Settings; moves the simulation clock (with mrp_controller) |

## Run
```
make ui-build        # builds into system/web/public/ui (git-ignored); part of make dev / test-e2e / screenshots
make dev             # the stack; then sign in and open http://localhost:<WEB_PORT>/ui
cd system/ui && pnpm dev    # rebuilds the bundle on every save (vite build --watch); reload the page
make test-ui         # Vitest; make lint covers eslint + tsc
```
There is no Vite dev server, no proxy and no mock mode: one origin, the web app's.

## How it gets data
```
her pages ── her client (src/api/client.ts: listCases, getRisk, listSuppliers)
                └─ src/api/adapt.ts (engine answer → her types, pure)
                     └─ api.* ── same-origin, session cookie ──▶ system/web /api/ui/* ──▶ agent API /ui/*
```
- `src/api/client.ts` is the only file that calls the server (lint forbids `fetch` elsewhere). No token, no env var in the bundle.
- **Two type files:** `api/engine.ts` is what the routes answer; `api/types.ts` is Iadi's view types (her API contract). `api/adapt.ts` maps one to the other and computes nothing the engine decides (urgency, proposal, impact, margins, lateness). A field the engine has no data for is optional in her types and not drawn.
- `GET /api/ui/me` is asked first: name, role, capabilities, language, and **the day to open on**. The browser clock is never used.
- Every data call carries `as_of`. The day lives in the hash route: `#/`, `#/events/<key>` (Supplier follow-up with that case open), `#/orders`, `#/suppliers`, `#/suppliers/<account>`, `#/confirmations`, `#/customers`, `#/settings`, each with `?as_of=YYYY-MM-DD` (and `&mode=with_slip`).

| Call | Used by |
|---|---|
| `GET /api/ui/me` | the shell |
| `GET /api/ui/events?as_of&mode` | Supplier follow-up, Orders at risk, the supplier drawer (the day's delays of the supplier) |
| `GET /api/ui/day-status?as_of&mode` | before every call on a day's engine run (events, case, links, Cyberplan, customers, day decisions): `computing` = the agent runs the day in the background; the page says "Computing this day…" and asks again every second (at most 3 min), instead of running into the 10 s limit (#51) |
| `GET /api/ui/day-decisions?as_of&mode` | Supplier follow-up's tabs: the latest planner action per decided item of the day |
| `GET /api/ui/events/<key>?as_of&mode`, `…/links`, `…/decisions` | the opened case |
| `GET /api/ui/events/<key>/mrp?as_of&mode` | the case: Cyberplan's proposal per production order, in its own columns beside our estimate |
| `GET /api/ui/events/<key>/email-text?as_of&mode` | the case, only on the click "Show the email" and only while `me.show_email_text` is true |
| `POST /api/ui/events/<key>/decisions` | accept / edit / reject, "Mark as sent" (accept), "Mark as resolved" (reject): one audit row each |
| `GET /api/ui/events/<key>/draft?lang` | only on the click "Show draft" (it runs the email agent and writes an audit row) |
| `POST /api/ui/events/<key>/draft-use` | copy / open in the mail app (the kind and the language, never the text) |
| `POST /api/ui/events/<key>/assistant` | the heron panel on the case: why / which customers / what if / a question (read-only) |
| `GET /api/ui/suppliers?as_of` | Supplier analysis (agent `GET /ui/suppliers`: per supplier account, only what was known on the day) |
| `GET /api/ui/confirmations?as_of` | Confirmations (agent `GET /ui/confirmations`: the nightly's stored checks, emails sent by the day; empty with `available: false` when the server has no `CONFIRMATIONS_STORE`) |
| `GET /api/ui/customers?as_of&mode` | Customer deliveries |
| `GET /api/ui/sim`, `POST /api/ui/sim/clock` | the simulation band; the clock for admin / mrp_controller |
| `GET /api/ui/admin/users`, `POST /api/ui/admin/users/<id>`, `…/role` | Settings (admin) |
| `POST /api/ui/sign-out` | sign-out, then the login page |

## Her design on the engine
- **Tabs to do / waiting / resolved** come from the append-only decision log of the day (`adapt.ts` `statusOf`): no decision = to do; accept or edit of a proposal that asks the supplier something = waiting (the answer comes as a new email, a new item); reject, or accept of an `accept` proposal = resolved.
- **"Mark as sent" records the planner's decision (accept); nothing is sent.** "Mark as resolved" asks first (urgent and medium warn with the customer lines still late), needs a reason and records a rejection.
- **The impact tree** is one column per production order with the customer lines it delivers to (the engine's links), every computed date with "our estimate"; links are drawn 100 at a time with "n of total"; the customer-line counts are the server's.
- **Orders at risk**: sources "Supplier email" / "Risk model", the engine's priority order, customer lines late (no money value: the engine has none).
- **Supplier analysis**: score = on-time share of received lines (within 7 days of the original promise), shown with at least 5 received lines; unscored suppliers are listed last and stay off the podium.
- **Not in the live app** (no backend, or no engine output / planner decision): her confirmation ledger and its analysis panel (the list itself is live, #53), the notifications bell, Time pass and Reset demo, scripted assistant answers, the live summary, contacts and the call dialog, company data, spend, history charts. Her mock mode stays in her repo.

## Rules this app keeps
- **Nothing is sent.** The draft can be copied or opened in the planner's mail app; "Mark as sent" records a decision. No label says otherwise (tested).
- **"Our estimate"** on every computed date and number of the case, always; on a card when the engine says so.
- **"Check the link by hand"** on a card and in the case when the email → PO link is not high confidence; then no draft.
- **Stock**: the API's localised trace line as given. No note = no line (never 0).
- **No real value outside the page**: no `console.*`, no snapshot tests; browser storage only in `src/api/prefs.ts` for the viewer's theme, text size and collapsed navigation (three fixed keys, never API data). Tests use hand-written objects in `src/test/fixtures.ts` (invented codes); page tests run the real adapter over mocked routes (`src/test/mockClient.ts`).
- Italian by default; the language is the web app's cookie (`innova_lang`). Dates without times. Text size (100–150 %) and dark mode from her top bar.

## Start the live setup (this machine)
```
APP=$HOME/Downloads/Innova_Work/app_live_2026-11-20/data
make dev MACHINE=silver DATA_DIR=$APP STOCK_MODE=on DEMO_REAL_DATA=true SHOW_EMAIL_TEXT=true ROLE_MODEL=v2
```
`SHOW_EMAIL_TEXT=true` and the other switches are given on the command line for this run only; the repo default stays off.

## Start with the simulation band (demo)
The band shows while the API has `SIM_ROOT` and `SIM_ID`; see the 20 Nov notes in `docs/reference/decisions.md` (run `innova-agent simulate`, then the API and `next dev` on free ports with those two variables).

## Files
| File | What |
|---|---|
| `src/App.tsx` | her shell: sidebar by role with counts, top bar (day, text size, theme, language, user menu), data banner, simulation band, toast |
| `src/pages/FollowUpPage.tsx`, `CaseExtras.tsx` | Supplier follow-up and the opened case; the engine's parts of the case (facts, email, Cyberplan, draft, decisions, log) |
| `src/pages/RiskPage.tsx`, `SuppliersPage.tsx`, `Customers.tsx`, `Settings.tsx` | the other screens |
| `src/components/` | her Impact tree and tables, Urgency, ConfirmDialog, SupplierDrawer, the heron Assistant (+ `AssistantAnswer.tsx`) and avatars |
| `src/api/client.ts`, `adapt.ts`, `engine.ts`, `types.ts` | the calls, the adapter, the engine's and her types |
| `src/api/useLoad.ts`, `session.ts`, `prefs.ts` | one request per key; login / mail / clipboard; theme, text size, collapsed navigation |
| `src/route.ts`, `format.ts`, `labels.ts`, `i18n.ts`, `lib/text.ts` | hash routes, dates and numbers, the engine-side labels (it / en), her labels, her text helpers |
| `src/ui/` | her icons; source / by-hand marks; loading, error and estimate marks; the simulation band |
| `src/index.css`, `src/styles/` | her stylesheets unchanged, then `engine.css` (focus, reduced motion, contrast, marks, the parts she has no rule for) |
