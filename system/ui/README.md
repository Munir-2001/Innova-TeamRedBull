# system/ui — Iadi's frontend, connected to the engine

A Vite + React app with Iadi's look (her CSS and icons), served by the web app at **`/ui`** behind the same login.
It has three screens, all on the engine's output: **Today**, **Delay event detail**, **Orders at risk**.
Customer deliveries and the assistant are links to the web app (same origin, same session).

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
- Every data call carries `as_of`. The day lives in the hash route: `#/`, `#/orders`, `#/events/<key>`, each with `?as_of=YYYY-MM-DD` (and `&mode=with_slip`).

| Call | Used by |
|---|---|
| `GET /api/ui/me` | the shell |
| `GET /api/ui/events?as_of&mode` | Today, Orders at risk |
| `GET /api/ui/events/<key>?as_of&mode`, `…/links`, `…/decisions` | event detail |
| `POST /api/ui/events/<key>/decisions` | accept / edit / reject (one audit row) |
| `GET /api/ui/events/<key>/draft?lang` | only on the click "Show draft" (it runs the email agent and writes an audit row) |
| `POST /api/ui/events/<key>/draft-use` | copy / open in the mail app (the kind and the language, never the text) |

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
| `src/App.tsx` | the shell: navigation, day picker, data banner, language, toast |
| `src/pages/Today.tsx`, `EventDetail.tsx`, `OrdersAtRisk.tsx` | the three screens |
| `src/api/client.ts`, `types.ts`, `useLoad.ts`, `session.ts` | the calls, their types (hand-written), one request per key, login / mail / clipboard |
| `src/route.ts`, `format.ts`, `i18n.ts` | hash routes, dates and numbers, every label (it / en) |
| `src/ui/Icon.tsx`, `Badges.tsx`, `States.tsx` | Iadi's icons; urgency / source / by-hand marks; loading, error and estimate marks |
| `src/index.css` | Iadi's stylesheet, unchanged, plus one block of additions at the end (focus ring, reduced motion, new parts, contrast) |

## From the prototype, and not
Kept: the layout, class names, icons and stylesheet. Removed before the first commit: the mock data, the hard-coded user, the scripted walkthrough ("Time pass", "Reset"), "Mark as sent" and the waiting state, the email thread and its translation, Supplier analysis, the confirmations pages (they stay in Iadi's repo until #53), the logo files. The tabs are the engine's groups (late / confirmed / open question). See `docs/reference/decisions.md` (20 Nov 2026).
