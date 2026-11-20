# UI read API contract (Phase 0.5)

The web app reads everything through these agent endpoints. Screens depend only on these
shapes, never on raw DATA_DIR columns, so the live package and the generated test fixtures show
the same screens. All endpoints are internal (header `X-Internal-Token`), read-only, and
**as_of-aware**: every response is computed as if today were `as_of`, using only facts known by
then (`sent_at <= as_of`, `d_received <= as_of`, …). Default `as_of` = today.

Conventions: dates `YYYY-MM-DD`; datetimes ISO-8601 with offset; `wd` = Italian working days
(signed: negative = in the past). Line key in URLs: `{a}-{s}-{n}-{r}` (all strings).
Display code: `{a[2:]}/{n zero-padded to 5}·{r}` e.g. `25/06485·10`. All numbers are numbers,
not strings. Lists return `{ "as_of": ..., "items": [...] }` unless stated.

## Shared shapes

```ts
type State = "ordered" | "awaiting_confirmation" | "confirmed_on_time" | "confirmed_late"
           | "at_risk" | "overdue" | "shipped" | "received" | "cancelled";
type ThreadState = "waiting_on_supplier" | "waiting_on_innova" | "closed" | "none";
type Confidence = "high" | "medium" | "low";

type SupplierRef = { account: string; name: string | null; group: string };   // name only if a reference file provides it
type ItemRef = { code: string; description: string | null };

type Promise = {
  date: string | null;            // latest supplier promise known at as_of
  source: "email" | "erp" | null; // erp only when as_of >= export date (d_due is end-state)
  known_on: string | null;
  previous: string | null;        // the promise before the latest one (for strike-through)
};

type Risk = {
  score: number | null;           // 0–100 from p_late_order_time; null = no score
  reasons: { code: RiskReason; text: string }[];   // ordered, most important first
};
type RiskReason = "promise_after_need" | "promise_slipped" | "no_confirmation" | "overdue"
                | "need_date_near" | "supplier_history" | "model_score";

type LineRow = {
  key: string; display: string; a: string; s: string; n: string; r: string; order_code: string;
  supplier: SupplierRef; item: ItemRef; qty: number;
  d_order: string;
  need_date: string;              // v1: d_original (configurable, see data dictionary §2)
  need_wd: number;                // wd from as_of to need_date
  promise: Promise;
  gap_wd: number | null;          // promise − need in wd (+ = late); null if no promise
  state: State;
  risk: Risk;
  downstream: { prod_orders: number; customer_lines: number };
  last_email: { email_id: number; sent_at: string; direction: "supplier_to_innova" | "innova_to_supplier"; summary: string | null } | null;
  thread: { state: ThreadState; since: string | null };
};
type LineLite = Pick<LineRow, "key" | "display" | "supplier" | "item" | "qty" | "need_date" | "state">;
```

## Endpoints

### `GET /ui/meta`
`{ today, data_start, data_end, synthetic: boolean, need_date_source: "d_original" }`
(`data_end` = export date; the as_of picker is bounded by `data_start..today`.)

(`GET /today`, the v1 KPI screen, was removed on 3 Nov 2026: Today reads `/ui/events`.)

### `GET /lines?as_of&scope=at_risk|open|all&horizon_wd=10&supplier&group&state&risk_min&q&limit&offset`
`{ as_of, total, items: LineRow[] }`. `scope=at_risk` (default): open lines whose state is
`confirmed_late | at_risk | overdue`, or whose need date is within `horizon_wd` and not yet
confirmed on time, or whose risk score ≥ 60. Sorted by need date, then gap desc.
`state` and `supplier` may be repeated. `q` matches display code, item code, supplier account/name.

### `GET /lines/{key}?as_of`
```ts
LineRow & {
  warehouse: string | null; price: number | null;
  received_on: string | null;                 // only if <= as_of
  promises: { date: string; known_on: string; source: "erp" | "email"; email_id: number | null }[];
  timeline: { id: string; at: string; kind: "erp" | "email_in" | "email_out";
              event: string;                  // erp: order_placed | receipt | due_changed ; email: llm event_type or annotation event_type
              title: string; summary: string | null; confidence: Confidence | null; email_id: number | null }[];
  downstream_detail: {
    prod_orders: { prod_order: string; product: string; d_needed: string; prod_due: string | null }[];
    customer_lines: { customer_line: string; customer: string; d_requested: string | null; d_confirmed: string | null }[];
  };
  followups: FollowUp[];                      // history (empty until Phase 3)
}
```
404 if the line was ordered after `as_of`.

### `GET /emails/{email_id}?as_of`
`{ email_id, sent_at, direction, subject, body, sender_tag }` — only for the expand in the
timeline. 404 if `sent_at > as_of`. Never logged.

### Retired endpoints (4 Nov 2026)
`GET /followups`, `GET /inbox`, `GET /suppliers`, `GET /suppliers/{account}`, `GET /suppliers.csv`, `GET /counts` and the `/queue` endpoints were removed with the Inbox, Follow-ups and Suppliers screens. Their code is in `archive/parked/`. They now answer 404.

### `GET /search?q&as_of`
`{ lines: LineLite[] (≤8), suppliers: SupplierRef[] (≤5), items: ItemRef[] (≤5) }`

### `GET /settings/overview?as_of` (admin screens)
`{ thresholds: { no_confirmation_wd: 3, no_reply_wd: 2, need_date_near_wd: 5, overdue_no_news_days: 5, high_risk_score: 70, max_per_supplier_week: 3 },
   preview_last_week: Record<trigger, number>, do_not_chase: SupplierRef[], holidays: string[] /* current year */,
   users: { id, email, display_name, role, is_active }[] }`

## Roles, capabilities and planner scoping (3 Nov 2026, #12)
Settings (agent env only): `ROLE_MODEL=legacy|v2` (default legacy) and `PLANNER_SCOPING=off|on`
(default off). With the defaults every endpoint answers as before.

- **Caller.** The web adds `X-User-Id: <user id>` (from the signed session) to every agent call,
  next to `X-Internal-Token`, server-side only. Without the header the caller is an internal tool:
  no capability check; with `PLANNER_SCOPING=on` the scoped endpoints below answer 401 without it.
  A malformed, unknown or deactivated id is 401.
- **Roles.** Stored with the v2 names (migration 0006: planner → buyer, controller →
  mrp_controller). `/auth/verify` and `/auth/users/{id}` return the role named in the running
  model (legacy: planner / controller / admin; a stored `sales` reads as controller) plus
  `capabilities: Capability[]` and `scoped: boolean`.
- **Capabilities** (`innova_agent/roles.py`, the one table; the web checks these, never role
  names): `act_on_events` (decision, draft use), `approve_drafts` (queue), `reset_demo`, `export`,
  `manage_users`, `view_customers`. planner / buyer / mrp_controller: all but `manage_users`;
  controller / sales: `export`, `view_customers`; admin: all. Missing → 403 on `POST .../decision`,
  `POST .../draft-use`, `POST /ui/demo/reset`, `GET /ui/exports/*`.
- **Scope.** With `PLANNER_SCOPING=on` a buyer (legacy planner) sees only the items whose PO
  line supplier is assigned to them, or whose item's buyer code (`item_master.ar_codappr`) is.
  mrp_controller, sales and admin see all. Applied to the day's run (never to the pipeline):
  `GET /ui/events` (items and `summary` counted on the visible items; `scope: {suppliers,
  buyer_codes}` or null), the detail, `/links`, `/decisions`, `/decision`, `/draft`, `/draft-use`,
  `/assistant`, `GET /ui/exports/today.*`, `GET /ui/exports/decisions.*` (decisions on visible
  items of their day), `GET /ui/demo-cases` and the reset (cases picked from the visible items).
  **Out of scope is 404, never 403.** Not scoped (yet): the older read-model screens (`/lines`,
  `/customer-deliveries`).

### `GET /ui/admin/assignments` (needs `manage_users`)
`{ role_model, scoping: boolean, users: AssignedUser[], supplier_accounts: string[], buyer_codes:
string[] }`, `AssignedUser = { id, display_name, email, role, scoped, suppliers: string[],
buyer_codes: string[] }` (active users; `scoped` = the role is limited when scoping is on).
Without `X-User-Id` 401, without the capability 403.

### `PUT /ui/admin/assignments/{user_id}` (needs `manage_users`)
Body `{ suppliers: string[] /* 8 digits, known accounts */, buyer_codes: string[] }` replaces
the user's assignment → `AssignedUser`. Unknown account or bad format 422, unknown user 404. One
audit row `planner_assignment.update` with the counts only.

### `PUT /ui/admin/users/{user_id}/role` (20 Nov 2026; needs `manage_users`)
Body `{ role }` → `AssignedUser` (the role in the running model's names). The role must belong to
`ROLE_MODEL` (legacy: planner, controller, admin; v2: buyer, mrp_controller, sales, admin), else
422; stored in the v2 names. The caller's own role → 409 (the caller stays admin, so an admin
always remains); unknown or inactive user 404. One audit row `user.role_change` with
`{from, to}` (stored names) when the role changes; none when it is the same.

## Impact events (#11)

The day's items of the daily run (`pipeline.run.run_daily_triage`): **announced** delays (a
supplier email of `as_of`) and **predicted**-late PO lines (the week's `risk_scores` list), both
pushed through the same tool chain and ranked by urgency, then worst slack, then priority.
Module `system/agent/src/innova_agent/api/events.py`; internal token required.

Rules:
- `as_of` defaults to today, is never in the future and never after the package's
  `export_date` (the data ends there): both → 422. Missing or invalid contract package → 503.
- Predicted items are **our estimate** (`estimated: true`, `p_late` set). Announced and
  predicted are never mixed in one number: each card is one item of one source.
- `mode=announced` (default) uses the supplier's date (+ ship days); `with_slip` adds the
  supplier's p80 re-slip known at `as_of` (never earlier than announced).
- Accounts and codes only, no names; no truth column (`t_*`); no email text. The only `body`
  is our own draft (draft only, never sent), and the separate, optional `GET .../email-text`
  (off by default, below).

```ts
type Source = "announced" | "predicted";
type PlannerGroup = "late" | "confirmed" | "open_question";  // 16 Nov, plan S10
type Urgency = "High" | "Medium" | "Low";
type Proposal = "accept" | "ask_partial" | "chase_and_reconfirm_customers" | "chase";
type PoLineRef = { a: string; s: string; n: string; r: string };

type RunSummary = {
  as_of: string; announced: number; predicted: number; link_by_hand: number;
  by_urgency: Record<Urgency, number>; by_proposal: Record<Proposal, number>;
  by_group: Record<PlannerGroup, number>;  // every group, 0 included
  risk_scoring_date: string | null;   // the Monday the predicted list came from
  risk_selection: string;             // "top_k=50" | "p_min=0.6"
};

type EventCard = {
  key: string;                        // "announced-<event_id>" | "predicted-<event_id>"
  source: Source; event_id: number; as_of: string;
  event_key: string;                  // 16 Nov: stable across nights (below)
  po_line: PoLineRef; order_code: string /* display only */; item: string | null;
  supplier: string;                   // supplier account
  urgency: Urgency; action: Proposal; reason: string; priority: number;
  worst_slack: number | null;         // days; null = no customer line late
  customer_lines_hit: number; customers_hit: number; prod_orders_hit: number;
  short_qty: number; partial_qty: number | null; partial_by: string | null;
  link_by_hand: boolean;              // email → PO link needs a planner check
  group: PlannerGroup;                // 16 Nov: Late / Confirmed / Open question (below)
  drafted: boolean;
  new_arrival: string | null;         // last arrival date of the delayed line
  d_original: string | null; delay_days: number | null;
  p_late: number | null; expected_slip_days: number | null; top_reasons: string[] | null;  // predicted only
  estimated: boolean;                 // predicted, or the arrival was shifted
  // 3 Nov, #12 (presentation only; the engine's `reason` is unchanged)
  reason_line: Localized | null;      // one-line reason from the worst link, margin incl. T2; null = nothing hit
  supplier_late_share: number | null; // supplier_history: share of received lines > 7 days late
  supplier_p80_slip_days: number | null; // supplier_history: usual re-slip (p80 days)
  supplier_lines: number;             // received lines behind the late share (0 = no history)
  supplier_poor: boolean;             // late share >= the poor-supplier threshold (0.5, propose_action)
};

type ImpactLink = {
  level: number; need_item: string | null; demand_source: "as_built" | "bom";
  pa: string | null; ps: string | null; pn: string | null; pr: string | null;
  prod_code: string | null; prod_item: string | null; qty_needed: number | null;
  need_date: string | null; cover_base: string | null; cover_new: string | null; delay_days: number;
  d_plan_start: string | null; d_plan_end: string | null; new_completion: string | null;
  ca: string | null; cn: string | null; cr: string | null; customer: string | null;
  customer_due: string | null;
  customer_link_source: "mrp" | "as_built" | "none" | "bom" | "already_shipped" | null;
  customer_slack: number | null;      // customer margin incl. T2: due - (new completion + t2_days)
  hit: boolean; confidence: "high" | "medium" | "low" | null;
  t2_days: number;                    // 3 Nov, #7: T2 (production end -> shipment) in the margin
  t2_source: "median" | "p80" | "none"; // MARGIN_T2 and the produced item's family; none = 0
  // 9 Nov, post-parity (data-contract B10, B11)
  delay_working_days: number;         // delay_days in Italian working days
  slack_working_days: number | null;  // customer margin in Italian working days; < 0 = late
  customer_line_value: number | null; // the linked customer line's value as exported (EUR, no FX)
};
```

**Event key** (`event_key`, 16 Nov 2026, `steps/shared/engine/keys.py`): `event_id` is a row
number of the night's run and moves when linking is recomputed; `event_key` does not. Line-level
event: `<email_id>|<line_no>`; order-level event: `<email_id>|<line_no>|<a>|<s>|<n>|<r>` (codes
`upper(trim())`). Predicted items: `risk:<scoring Monday>|<rank>` (a rank, as their id). The
route `key` stays `announced-<event_id>` / `predicted-<event_id>`; decisions are stored and read
by `event_key`. Additive: no field was removed or renamed.

**One-line reason** (`reason_line`, `api/localize.py`): built from the worst link (the most
negative customer margin among the hit links, ties by the earliest need date; else, no customer
late, the earliest hit need date), e.g. IT "Serve all'ordine di produzione H202500020364 /1 il
02/07/2025, arriva il 09/07/2025, margine cliente −3 giorni (spedizione 2 gg inclusa)." / EN
"Needed by production order H202500020364 /1 on 02/07/2025, arrives 09/07/2025, customer margin
−3 days (incl. 2 d to ship)." BOM demand names the customer line ("Serve alla riga cliente R… (da
distinta)"). The arrival is the last announced part; dates dd/mm/yyyy; the margin part is left
out when the link has no customer slack.

### `GET /ui/events-meta`
`{ export_date, synthetic: boolean /* true only on the test fixtures */, demo_available: boolean /* DEMO_REAL_DATA, or the test fixtures */,
show_email_text: boolean /* SHOW_EMAIL_TEXT and an email_bodies table */,
tables: string[], risk: { scored_by, selection }, data_through: string | null, last_complete_day: string,
sim_id: string | null /* simulation mode on: the configured simulation's id */ }` — the
as_of picker is bounded by `export_date` and today. Added 17 Nov (additive): `data_through` = the
export's latest order / receipt / completion / shipment date (manifest; null on packages without
it), `last_complete_day` = the day before the nightly's run while the data is fresh, else the
data's end; `export_date` on packages without `run_date`. Today's default day does not use it:
an empty day after it only shows a link to it. `sim_id` (17 Nov, #51, additive): the simulation's
id while simulation mode is on (`SIM_ROOT` and `SIM_ID` set), else null.

### `GET /ui/events?as_of&source=all|announced|predicted&group=all|late|confirmed|open_question&mode=announced|with_slip&limit=200`
`{ as_of, mode, summary: RunSummary, items: EventCard[] }`, in the run's ranking (`limit` ≤ 1000;
`summary` counts the whole day, before `source`/`group`/`limit`; `summary.by_group` gives the
three group tabs their counts). `group` defaults to `all` (no filter).

**Planner group** (16 Nov, plan S10; `steps/s03_po_line/groups.py`): derived by code from the
event, never by the LLM; the 7 event types stay for extraction and labelling. Dates are the
engine's: the event's `new_date` and the PO line's `d_original`.
- `open_question`: a `solicitation` (even with a date), or no `new_date`;
- `late`: `new_date` > `d_original`, or no `d_original` (never hidden from the action cards);
- `confirmed`: on time or earlier.

Predicted items follow the same rule; their `new_date` is at least one day after `d_original`,
so they are always `late`.

### `GET /ui/events/{key}?as_of&mode`
The full `DayItem` of the run (`pipeline/models.py`): `key, source, event_id, event_key, as_of, event,
predicted, link_confidence, link_by_hand, arrival, supply, impact, supplier, proposal, draft,
tools_called` (tool names in call order), unchanged, plus `text` (3 Nov, #12): `{ reason:
Localized, reason_line: Localized | null, trace: Localized[], top_reasons: Localized[] | null }`
with `Localized = { it, en }` (`reason_line` as on the card),
the display text of `proposal.reason`, `proposal.trace` and `predicted.top_reasons`
(`api/localize.py`; presentation only, the machine strings stay byte-identical; an unknown
string passes through in both languages). 404 when `key` is not in that day's run.
`impact.summary` (the tool's `ImpactSummary`) also carries, since 9 Nov (data-contract B10,
B11): `max_delay_working_days: number`, `value_customers_late: number | null` (sum of the positive line
values of the distinct customer lines that ship late; null = a late line has no value) and
`value_po_delayed: number | null` (PO line value × delayed qty / ordered qty). The detail
screen shows `value_customers_late` as one line, "Valore esposto al ritardo" / "Value exposed
to the delay" (euro, two decimals, the UI language's separators; null = "—").

### `GET /ui/events/{key}/links?as_of&mode[&offset&limit]`
`{ as_of, mode, key, event_id, event_key, items: ImpactLink[], total }` — the impact tree of the detail
screen, in engine order. Optional paging (2 Nov, docs/reference/perf.md): `offset` (≥ 0, default 0) and
`limit` (1–5000, default: all); `total` = the event's links before paging. Without the two
parameters the answer is unchanged (every link), so the web needs no change.

### `GET /ui/customer-impact?as_of&mode&limit=1000` (20 Nov 2026; needs `view_customers`)
Customer deliveries at risk (screen 4; the review's B6), read from the day's scoped run like `/ui/events` (same as_of, mode, scope and 404 rules). Every impact link that names a customer line, grouped by `(ca, cn, cr)`; never the v1 `/customer-deliveries` (final-value dates).
`{as_of, mode, total, late, items: [{ca, cn, cr, customer, customer_due, new_completion, worst_slack, late, confidence, estimated, link_by_hand, links, items: [{key, event_key, source, order_code, supplier, urgency, late, estimated, link_by_hand}]}], scope}`
- `late`: a hit link with a negative customer margin (the engine's `late_links`); `worst_slack` the tightest margin, `new_completion` the latest, `confidence` the weakest of the line's links; the line's `items` by engine priority.
- Order: late first, then tightest margin, then due date. `total` and `late` count before `limit` (max 5000).
- Every date and margin is our estimate. Read-only.

Since 20 Nov 2026 the answer also carries `customer_lines_total` and `customer_lines_late`: the
distinct customer lines `(ca, cn, cr)` of **all** the event's links and how many are late by the
engine's rule (`late_links`), whatever the page; and `item_descriptions`, the description of each
`need_item` / `prod_item` on the page (see below).

**Item descriptions (20 Nov 2026).** `/ui/events`, `/ui/events/{key}` and `.../links` carry
`item_descriptions: {code: description}` for the item codes they show, read from the optional
`DATA_DIR/reference/items.parquet` (`item`, `description`; the same file the v1 read model
names). No file → `{}`. Presentation only, never logged.

### `GET /ui/events/{key}/mrp?as_of&mode` (20 Nov 2026)
Cyberplan's proposal next to our estimate (CLAUDE.md: shown side by side, never mixed).
`{ as_of, key, event_key, orders, with_proposal, items: [{ prod_code, prod_item, new_completion,
mrp_due, mrp_start, mrp_qty, mrp_exported_on }] }`. For every production order of the item's
links (`orders`), the latest `mrp_moves` (ORDER_MOD_HIS) message with `EXPDATE ≤ as_of` (Part B2;
ties: the highest `ID`); orders without one are left out (`with_proposal` = the rows).
`new_completion` = our estimate (the latest of the order's links); `mrp_*` = Cyberplan's values
as exported. The engine never reads `mrp_moves`. Same 404 / scope rules as the detail.

### `GET /ui/events/{key}/email-text?as_of&mode` (3 Nov, #12; off by default)
`{ key, email_id, body }`: the text of the item's email from the optional contract table
`email_bodies` (Part B9), read-only. **404 unless `SHOW_EMAIL_TEXT=true`** (agent setting,
default false), the item is announced and a body exists. The web asks for it only when
`events-meta.show_email_text` is true and shows it in a collapsed "Testo dell'email" card on the
detail. Never logged, never in the cards, the detail, the links, the exports, the assistant or
the drafts.

### `POST /ui/events/{key}/decision?as_of&mode`
Body `{ planner_action: "accept" | "edit" | "reject", event_key: string, reason: string /* ≤ 500 */, actor: string }`
→ `{ entry_id, logged_at, event_id, event_key, proposal }`. Calls the `log_decision` tool: one
append-only `audit_log` row (`action = "decision_logged"`, `entity_id` = the item's `event_key`
since 16 Nov, before that the bare event id; details `{proposal, planner_action, reason, as_of,
event_id, event_key, po_line: {a, s, n, r}}`, `po_line` = the item's PO line at decision time,
since 16 Nov); the proposal recorded is the item's action.
`event_key` (required since 17 Nov) is the item's `event_key` as the page showed it: when the route
key now names another event (a new night renumbered the rows), the agent answers **409** and writes
no row; the web asks the planner to reload the page.
Sends nothing and writes nothing else. Unknown key → 404; stale `event_key` → 409; invalid or
missing body field → 422. In simulation mode (`SIM_ROOT` and `SIM_ID` set, 17 Nov) the row's
details also carry `sim_id` (additive; no migration), so a simulated decision is never read as a
live one. `GET .../decisions` returns it on each entry (`sim_id: string | null`, 17 Nov, #51); the
event page's decision log then says "Recorded in simulation <first 6 characters>" /
"Registrata nella simulazione …".

### `GET /ui/events/{key}/decisions?as_of&mode`
`{ as_of, key, event_id, event_key, items: { id, at, actor, planner_action, reason, proposal }[],
stale_items: <same shape>[] }`, each oldest first (≤ 200 together): the `audit_log` rows with `entity_type = "delay_event"`, `action =
"decision_logged"`, `entity_id` = the item's `event_key` or (rows logged before 16 Nov) its bare
event id, **and** `details.as_of` = `as_of`. The day
is part of the filter because a predicted event id is a rank of that day's risk list (the same id
is another PO line on another day), and replay never shows a later decision. In demo mode
(`DEMO_REAL_DATA=true`, or the test fixtures), decisions before the latest demo reset naming the item and day are hidden (see `POST
/ui/demo/reset`). A row whose `details.po_line` differs from the item's current PO line (codes
`upper(trim())`) goes to `stale_items`, not `items`: a re-link moved the line-level key to another
PO line after the decision, so it is not this item's decision (the UI may say "decided on another
PO line"). Rows without `details.po_line` (logged before 16 Nov) stay in `items`. `stale_items`
was added 16 Nov (additive; missing means empty). Read-only; unknown key → 404; database down →
503. Added for the event detail's decision log (#12).

### `GET /ui/demo-cases` (demo mode: DEMO_REAL_DATA=true, or the test fixtures)
`{ anchor, window_start, window_end, cases: { role, label, label_text: { it, en }, key, event_id,
event_key, as_of, source, urgency, action, customer_lines_hit }[] }` (`label_text` added 3 Nov: `label` in
both languages, plural fixed). The replay window is 2025, cut at the package's `export_date`
and today; `anchor` (the demo's default replay day) is the window's busiest day of announced
delay emails (ties: earliest). Cases are **derived, not hard-coded** (`innova_agent/demo.py`):
the days are scanned busiest first (≤ 10), each role takes the first matching item of the day's
ranking not taken by an earlier role, in this order: `announced` (announced, drafted, not link
by hand), `predicted`, `high_customer_impact` (High with the most customer lines late), `accept`
(proposal accept, no demand hit). A role with no match is left out. `label` is one line saying
what the case shows. Cached per opened package. Real package → 409 unless
`DEMO_REAL_DATA=true` (agent env only, 3 Nov); no 2025 day → 409. Added 3 Nov: `missing:
Role[]` (roles with no case on the scanned days; the panel says so), `real_data: boolean`;
`DEMO_ANCHOR_DAY` (env, optional) sets `anchor` and is scanned first (outside the window → 409).
With planner scoping on, the cases come from the caller's visible items.

### `POST /ui/demo/reset` (demo mode: DEMO_REAL_DATA=true, or the test fixtures)
Body `{ actor: string /* 1..100 */ }` → `{ entry_id, logged_at, anchor, keys: string[], hidden }`.
Appends **one** `audit_log` row (`entity_type = "demo"`, `action = "demo_reset"`, `entity_id =
"synthetic"`, details `{anchor, keyed_by: "event_key", cases: {key, event_id, event_key,
as_of}[]}`; markers written before 16 Nov have no `keyed_by` and name the item by `event_id`);
nothing is deleted or updated. From then on, `GET /ui/events/{key}/decisions` hides, **in demo mode only**,
the decisions on an item of a day logged before the latest marker naming that item and day.
`hidden` = how many decisions this reset hid. The UI then returns to `anchor`. Live package without
`DEMO_REAL_DATA` → 409 (nothing written); database down → 503.

### `GET /ui/events/{key}/draft?as_of&mode&lang`
The supplier draft of the item in `lang` (`it` default, or `en`; anything else 422), added 3 Nov
2026 (#12). The web asks for both languages and lets the planner switch. `draft_supplier_email`
runs through the registry on the day's item: its proposal, event and impact (the item's own
`draft` from the daily run is unchanged). Same day, mode and as_of rules as the event detail;
unknown key 404.

```ts
type SupplierDraft = {
  key: string; event_id: number; as_of: string;
  action: Proposal; language: "it" | "en";
  supplier_language: string | null; // the supplier's language (ISO 639-1, contract
                                    // `supplier_profile`, 3 Nov); null = unknown
  drafted: boolean;               // false: see refused_reason, subject and body are ""
  refused_reason: string | null;  // "accept: nothing to send" | "link confidence medium: link by hand"
                                  // | "numbers check failed"
  subject: string; body: string;  // plain text, "\n" line breaks, dates dd/mm/yyyy
  source: "llm" | "template" | "none"; fallback_reason: string | null;
  draft_only: true;
};
```

One template per action (`chase`, `ask_partial`, `chase_and_reconfirm_customers`) and language.
Facts come only from tool outputs: PO number and line, item, quantity, original date, announced
date (a predicted item says "by our estimate" and gives no date of ours), partial quantity and
date, the number of customer order lines hit (never a customer name), and our requested date (the
earliest need date of a hit level-1 demand, if after the email date and before the new arrival).
Every number-bearing token of subject and body must pass the assistant's numbers check
(`assistant/validate.py`) against those outputs, else the draft is refused. A link-by-hand item
is always refused. There is no send endpoint.

**Email agent and audit row (17 Nov, #52).** The tool runs through the Email agent
(`agents/email.py`): provider `AGENT_EMAIL_PROVIDER`, else `LLM_PROVIDER` (empty = the draft is
the same as before). A cloud provider the guard refuses, or an error outside the tool, gives the
plain template (`source: "template"`, `fallback_reason` `cloud_refused` / `agent_error`). Each
agent run appends one `audit_log` row: `action = "agent_run"`, `entity_type = "event"`,
`entity_id` = the item's `event_key`, actor `agent`, details `{agent: "email", provider, model,
cloud, consent, source, fallback_reason, tools_called, calls, input_tokens, output_tokens,
duration_ms, traces: {tool, input_hash, output_hash, ok}[], language, drafted, refused_reason}`
plus `sim_id` in simulation mode. Never the subject or body. The web asks for both languages, so
one page view writes two rows. A link-by-hand item runs no agent and writes no row. A database
that is down costs the row, not the draft (logged by name only).

**Default language (3 Nov, #12).** The web opens the draft in the supplier's language when it is
`it` or `en`, in English for another known language (`de`, `fr`, `es`), else (unknown) in the UI
language; the draft box shows "lingua fornitore: EN" / "supplier language: EN" ("non nota" /
"unknown" when null). `defaultDraftLanguage` in `system/web/src/lib/drafts.ts`.

### `POST /ui/events/{key}/draft-use?as_of&mode`
Body `{ kind: "draft_copied" | "draft_opened", language: "it" | "en", event_key: string, actor: string /* 1..200 */ }`
→ `{ entry_id: number, kind }`. Appends one audit row (`entity_type = "delay_event"`, `entity_id`
= event id, `action` = kind, details `{key, event_key, as_of, proposal, language}`; no draft text;
`event_key` in the body and the details since 17 Nov, same 409 check as the decision). Called
by the web when the planner copies the draft or opens it in their mail app (a `mailto:` link with
subject and body and no recipient: the contract has no supplier address). 404 unknown key; 422
bad body; 409 stale `event_key`; 503 database unavailable. In simulation mode the details also
carry `sim_id` (17 Nov, as the decision).

### Simulation mode (17 Nov 2026, #51, #54)
On when the agent settings `SIM_ROOT` (the `innova-agent simulate --root` folder) and `SIM_ID`
(one simulation under it) are both set; both empty by default. The folder is only read
(`innova_agent/sim_mode.py`): `sim.json` and `days/<YYYY-MM-DD>.json` (counts). No id, code or
text. A bad `SIM_ID` (not 8–64 hex characters), a missing or foreign `sim.json`, or one without a
range → 503 naming the problem.

**`GET /ui/sim`** → `{ enabled: false }` when off; else `{ enabled: true, sim_id, start, end,
status /* sim.json: running | done */, source /* export | store */, days_total /* calendar days of
the range */, days_done /* day files */, days: { day, emails, events, announced, predicted, high,
medium, low, link_by_hand }[] }`, days in order (files of another sim_id or outside the range
are ignored). Every role.

**`GET /ui/sim/clock`** → `{ enabled: false }` when off; else `{ enabled: true, sim_id, start, end,
day, entry_id?, set_at? }`. `day` is the simulated day: the latest `audit_log` row with
`entity_type = "sim"`, `action = "sim_clock_set"`, `entity_id = sim_id` (details `{day}`); no row →
`start` and no `entry_id`. Every role (the web shows the band to everyone and uses `day` as the
default `as_of`).

**`POST /ui/sim/clock`** body `{ day: "YYYY-MM-DD", actor: string /* 1..100 */ }` → the clock as
above. Appends **one** `sim_clock_set` row (never an update or a delete; latest wins); no file is
written. admin and mrp_controller only (stored role; a legacy `controller` is the same role),
others 403; no user header = an internal tool, allowed. Off → 404; `day` outside `[start, end]` or
after the package's `export_date` → 422; database down → 503.

### `GET /ui/exports/today.{csv|pdf}?as_of&mode&source&urgency&lang`
### `GET /ui/exports/decisions.{csv|pdf}?start&end&lang`
Exports, added 3 Nov 2026 (#12). Read-only, internal token like every `/ui` endpoint; the web
streams them through `/api/exports/{today|decisions}?format=csv|pdf&…` (session required, the
language taken from the UI cookie). `lang` = `it` (default) or `en`; other formats or languages 422.

- **Today**: the day's items in the run's ranking, filtered like `/ui/events` (`source`
  `all|announced|predicted`, repeatable `urgency`), same as_of and mode rules. Columns: rank,
  source, urgency, PO line, item, supplier account, delay or estimated arrival, customer lines
  late, worst margin, proposal, priority, planner decision (the latest `decision_logged` on the
  item that day, hidden by a demo reset in demo mode as in the event detail; a row
  logged on another PO line than the item's current one does not count). Predicted
  items and estimated arrivals carry "nostra stima" / "our estimate". File `oggi-<as_of>` /
  `today-<as_of>`.
- **Decision log**: the `decision_logged` audit rows logged from `start` to `end` (Italian
  calendar days, both included; `start > end` or more than 366 days → 422), oldest first, at most
  10,000. Columns: event key (`announced-<event_id>` with the id of the night the decision was
  logged; predicted ones marked our estimate), as_of, proposal, planner action, reason, actor,
  time (Europe/Rome). Rows keyed by `event_key` (since 16 Nov) and by the bare event id (before)
  are both listed; with planner scoping, a row is kept when its key (or old id) is in that day's
  visible items. File `registro-decisioni-<start>-<end>` /
  `decision-log-<start>-<end>`.

CSV: UTF-8 with BOM, one header row, `;` separator in Italian (decimal comma) and `,` in English.
PDF: A4 landscape, Geist (embedded), title, filters, the our-estimate note, page numbers. Labels,
numbers (`1.234,5` / `1,234.5`) and dates (dd/mm/yyyy) follow `lang`. `Content-Disposition:
attachment`, `Cache-Control: no-store`.

### `POST /ui/events/{key}/assistant?as_of&mode`
The assistant panel of the event detail (docs/reference/agent-plan.md §4 flow 3), **rule-based by
default**: a keyword router (English and Italian) picks the kind, the tools run through the
registry, a template renders the answer, and a validator checks that every number of the text
comes from a tool output. Nothing is sent. Each answer appends one `audit_log` row (17 Nov,
#52): `action = "agent_run"`, `entity_type = "event"`, `entity_id` = the item's `event_key`, actor
= the body's `actor` (else `agent`), details `{agent: "analysis", provider ("none" on the rules
path), model, cloud, consent, source, fallback_reason, tools_called, calls, input_tokens,
output_tokens, duration_ms, traces: {tool, input_hash, output_hash, ok}[]}` plus `sim_id` in
simulation mode. Never the question or the answer. A database that is down costs the row, not the
answer (logged by name only).

**Model loop (optional).** With `ASSISTANT_MODE=llm` **and** `LLM_PROVIDER=ollama` (default
`ASSISTANT_MODE=rules`: no LLM runs), the model answers instead (`assistant/llm_loop.py`): it sees
only the read-only tools (`read_email`, `find_po_line`, `expected_arrival`, `stock_and_supply`,
`impact`, `supplier_history`, `propose_action`), at most 6 tool calls in 30 s, each through the
registry; its text must pass the same numbers check over all its tool outputs and the day's item
outputs. Any failure returns the rule-based answer with `fallback_reason`. A body with `what_if`
always takes the rules. Real qwen2.5:14b check: run on silver when GPU free.

Body `{ question: string /* 1..500, trimmed */, what_if?: { date: "YYYY-MM-DD", qty?: number /* > 0 */, fraction?: number /* (0, 1] */ }, lang?: "it" | "en", actor?: string /* 1..200, the audit row's actor; 17 Nov */ }`
(`qty` and `fraction` not both). `what_if` forces the kind `what_if` and overrides the date and
share read from the question. `lang` (added 3 Nov 2026) is the web's UI language: the answer's
language when the question's words are ambiguous (as many Italian as English marker words, e.g. a
bare date); a question clearly in one language is answered in it. Absent = `en` (as before).

```ts
type AssistantAnswer = {
  kind: "why" | "what_if" | "customers" | "unknown";
  text: string;                       // plain text, lines separated by "\n"
  language: "it" | "en";              // from the question's words; a tie gives `lang` (default en)
  tools_called: { name: string; input: Record<string, unknown> }[]; // a tool output passed as
                                      // input is shown by reference ("output of impact (day's run)")
  numbers_ok: boolean;                // every number-bearing token of `text` is in a tool output
  facts: Record<string, string | number | null>; // the key numbers shown, by name
  as_of: string; key: string;
  estimated: boolean;                 // predicted item, shifted arrival, or a what-if
  source: "rules" | "llm";            // "llm" = the model loop answered (facts is then {} and
                                      // tools_called is the model's own calls)
  fallback_reason: string | null;     // why the model's answer was not used: timeout |
                                      // provider_error | too_many_tools | forbidden_tool |
                                      // unknown_tool | bad_args | empty_answer | numbers_check
  model: string | null;               // the model tried (null in rules mode)
};
```

| kind | tools | answer |
|---|---|---|
| `why` (why / perché / motivo) | `propose_action` on the day's impact, supply, supplier history | urgency, action, the engine's reason and trace, customer lines late, worst margin, max delay, priority |
| `what_if` (what if / e se / se arriva / cosa succede) | `expected_arrival` (current), `impact` with `arrivals` (mode `announced`: the dates are taken as given), `propose_action` on that impact | now vs after: demands hit, customer lines late, worst margin, action, urgency |
| `customers` (which customers / who / quali clienti / chi) | `impact` (current) | the late customer lines (hit and slack < 0, one per line, worst slack), most late first, at most 10, then "and N more" |
| `unknown` | none | the three question types |

What-if parsing: a date (`2025-07-10`, `10/07/2025`, `10 Jul`, `10 luglio`, `July 10`, a weekday =
the next one after as_of, `today/oggi`, `tomorrow/domani`; no year = the next one on or after
as_of) and an optional share (`half`/`metà`, `30%`, `20 pcs`/`20 pezzi`). The share goes on that
date and the rest stays at the current expected arrival; no share = the whole quantity. No date →
the answer asks for one and calls no tool. A predicted item gets its pseudo-event back
(`assistant/context.py`). Unknown key → 404; bad body or as_of → 422; package missing → 503.
