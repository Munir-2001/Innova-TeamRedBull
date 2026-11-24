# system/ui — Iadi's frontend, connected to the engine

A Vite + React app with Iadi's look (her CSS and icons), served by the web app at **`/ui`** behind the same login. It is the **only frontend**: `system/web` keeps the sign-in (in the same look), the `/api/ui/*` handlers and the redirects of the retired screens.

Screens, all on the engine's output: **Supplier follow-up** (her `followup` page; was "Today" until 24 Nov), **Delay event detail** with the **assistant**, **Orders at risk**, **Customer deliveries** (read-only), **Settings** (admin: users, roles, supplier assignments), and the **simulation band** while the API's simulation mode is on.

| Role | Screens (decided by the server: `/api/ui/me.screens`, enforced on every data route) |
|---|---|
| sales | Customer deliveries only, read-only |
| buyer, mrp_controller (legacy planner) | Today, Orders at risk, event detail (decide, draft, assistant), Customer deliveries |
| legacy controller | the same screens, read-only (no `act_on_events`) |
| admin | all of the above, plus Settings; moves the simulation clock (with mrp_controller) |

## Run
```
make ui-build        # builds into system/web/public/ui (git-ignored); part of make dev / test-e2e / screenshots
make dev             # the stack; then sign in and open http://localhost:<WEB_PORT>/ui
cd system/ui && pnpm dev    # rebuilds the bundle on every save (vite build --watch); reload the page
make test-ui         # Vitest; make lint covers eslint + tsc
```
There is no Vite dev server and no proxy: one origin, the web app's.

## How it gets data
```
browser (this app) ── same-origin, session cookie ──▶ system/web  /api/ui/*  ──▶ agent API /ui/events*
```
- `src/api/client.ts` is the only file that calls the server (lint forbids `fetch` elsewhere). No token, no env var in the bundle.
- The handlers are in `system/web/src/lib/ui-api.ts` (one `uiRoute(...)` per route): session, capability, Origin and JSON content type on POST, the actor from the session, errors as codes.
- `GET /api/ui/me` is asked first: name, role, capabilities, language, and **the day to open on**. The browser clock is never used: on the live export today is after the data.
- Every data call carries `as_of`. The day lives in the hash route: `#/`, `#/orders`, `#/events/<key>`, `#/customers`, `#/settings`, each with `?as_of=YYYY-MM-DD` (and `&mode=with_slip`).
- The old web URLs (`/`, `/orders`, `/events/<key>`, `/customers`, `/simulation`, `/settings`) redirect here, day and mode kept.

| Call | Used by |
|---|---|
| `GET /api/ui/me` | the shell |
| `GET /api/ui/events?as_of&mode` | Today, Orders at risk |
| `GET /api/ui/events/<key>?as_of&mode`, `…/links`, `…/decisions` | event detail (`links` carries the server's customer-line counts over all links, and the item descriptions) |
| `GET /api/ui/events/<key>/mrp?as_of&mode` | event detail: Cyberplan's proposal per production order (its move messages exported on or before the day), in its own columns beside our estimate |
| `GET /api/ui/events/<key>/email-text?as_of&mode` | event detail, only on the click "Show the email" and only while `me.show_email_text` is true (the agent's `SHOW_EMAIL_TEXT`, off by default) |
| `POST /api/ui/events/<key>/decisions` | accept / edit / reject (one audit row) |
| `GET /api/ui/events/<key>/draft?lang` | only on the click "Show draft" (it runs the email agent and writes an audit row) |
| `POST /api/ui/events/<key>/draft-use` | copy / open in the mail app (the kind and the language, never the text) |
| `POST /api/ui/events/<key>/assistant` | the assistant panel: why / which customers / what if / a question (read-only, one call per click) |
| `GET /api/ui/customers?as_of&mode` | Customer deliveries (agent `GET /ui/customer-impact`: the day's engine links by customer line) |
| `GET /api/ui/sim`, `POST /api/ui/sim/clock` | the simulation band; the clock for admin / mrp_controller |
| `GET /api/ui/admin/users`, `POST /api/ui/admin/users/<id>` | Settings (admin): users, supplier assignments |
| `POST /api/ui/admin/users/<id>/role` | Settings (admin): change a role (strict `{role}`; the agent takes the running model's roles only, refuses the admin's own role with 409, writes one audit row `user.role_change`) |
| `POST /api/ui/sign-out` | sign-out, then the login page |

## Live data shown (20 Nov)
- **Item descriptions** next to the item code on Today, Orders at risk and the event (its item, the tree's components and products): the agent's `item_descriptions` map, read from `DATA_DIR/reference/items.parquet` (`item`, `description`; on the live folder built from the ERP item master). No file: the code alone.
- **The supplier's email** on the event, read-only, on the click only, when the server allows it (`SHOW_EMAIL_TEXT=true` and an `email_bodies` table in the package). The text stays on the page: never copied, stored or logged by this app. Off by default; set it only when starting the live setup (below).
- **Cyberplan proposal (MRP)**: a section of its own on the event: per production order, our estimate of the new completion and, in separate columns, Cyberplan's proposed due date, start and the day of its message. Never one mixed number.
- **Customer lines on the event**: the caption uses the server's totals (`customer_lines_total`, `customer_lines_late`), never a count of the rows drawn.

## Start the live setup (this machine)
```
APP=$HOME/Downloads/Innova_Work/app_live_2026-11-20/data
make dev MACHINE=silver DATA_DIR=$APP STOCK_MODE=on DEMO_REAL_DATA=true SHOW_EMAIL_TEXT=true ROLE_MODEL=v2
```
`SHOW_EMAIL_TEXT=true` and the other switches are given on the command line for this run only; the repo default stays off. Add `ROLE_MODEL=v2` only if the stack already runs the v2 roles.

## Start with the simulation band (demo)
The band shows while the API has `SIM_ROOT` (a folder written by `innova-agent simulate`) and `SIM_ID` (the simulation's id). The compose stack does not pass them or mount the folder yet (a deployment change for the owner), so run the two processes on the host, on free ports, next to the running stack:
```
APP=$HOME/Downloads/Innova_Work/app_live_2026-11-20/data
SIMS=$HOME/Downloads/Innova_Work/app_live_2026-11-20/sims          # outside DATA_DIR and the repo
cd system/agent
MACHINE=silver STOCK_MODE=on uv run innova-agent simulate --package "$APP" --root "$SIMS" --from 2025-11-17 --to 2025-11-28
#   prints: sim <SIM_ID>: N days run ...
MACHINE=silver DATA_DIR="$APP" STOCK_MODE=on DEMO_REAL_DATA=true SHOW_EMAIL_TEXT=true \
  SIM_ROOT="$SIMS" SIM_ID=<SIM_ID> DATABASE_URL=<the stack's database URL> INTERNAL_API_TOKEN=<from .env> \
  uv run uvicorn innova_agent.api.main:app --port 8030
cd ../web && AGENT_API_URL=http://localhost:8030 INTERNAL_API_TOKEN=<from .env> AUTH_SECRET=<from .env> AUTH_TRUST_HOST=true \
  pnpm exec next dev --port 3030                                    # then http://localhost:3030/login -> /ui
```
Admin and mrp_controller move the simulated day from the band (one audit row each); every screen then opens on that day. Leave `SIM_ROOT` / `SIM_ID` unset and the band is gone. `make ui-build` first if the bundle is not built.

## Rules this app keeps
- **Nothing is sent.** The draft can be copied or opened in the planner's mail app. No label speaks of sending except the line that says so (tested).
- **"Our estimate"** on every computed date and number in the detail, always; on a card when the engine says so.
- **"Check the link by hand"** on a card and in the detail when the email → PO link is not high confidence; then no draft.
- **Stock**: the API's localised trace line as given. Nothing is computed or worded here; no note = no line (never 0).
- **No real value outside the page**: no `console.*`, no `localStorage` / `sessionStorage`, no snapshot tests (lint). Tests use the hand-written objects in `src/test/fixtures.ts` (invented codes).
- Italian by default; the language is the web app's cookie (`innova_lang`). Dates without times.

## Files
| File | What |
|---|---|
| `src/App.tsx` | the shell: navigation by role, day picker, data banner, simulation band, language, sign-out, toast |
| `src/pages/Today.tsx`, `EventDetail.tsx`, `OrdersAtRisk.tsx`, `Customers.tsx`, `Settings.tsx` | the screens |
| `src/pages/Assistant.tsx` | the assistant panel on the event detail |
| `src/ui/SimBand.tsx` | the simulation band and clock |
| `src/api/client.ts`, `types.ts`, `useLoad.ts`, `session.ts` | the calls, their types (hand-written), one request per key, login / mail / clipboard |
| `src/route.ts`, `format.ts`, `i18n.ts` | hash routes, dates and numbers, every label (it / en) |
| `src/ui/Icon.tsx`, `Badges.tsx`, `States.tsx` | Iadi's icons; urgency / source / by-hand marks; loading, error and estimate marks |
| `src/index.css` | Iadi's stylesheet, unchanged, plus one block of additions at the end (focus ring, reduced motion, new parts, contrast) |

## From the prototype, and not
Kept: the layout, class names, icons and stylesheet. Removed before the first commit: the mock data, the hard-coded user, the scripted walkthrough ("Time pass", "Reset"), "Mark as sent" and the waiting state, the email thread and its translation, Supplier analysis, the confirmations pages (they stay in Iadi's repo until #53), the logo files. The tabs are the engine's groups (late / confirmed / open question). See `docs/reference/decisions.md` (20 Nov 2026).
