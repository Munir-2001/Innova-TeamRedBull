# UI read API contract (Phase 0.5)

The web app reads everything through these agent endpoints. Screens depend only on these
shapes, never on raw DATA_DIR columns, so swapping synthetic for real data (Phase 1) does not
change any screen. All endpoints are internal (header `X-Internal-Token`), read-only, and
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

### `GET /today?as_of`
```ts
{ as_of, greeting: { weekday: string, date: string },
  kpis: Record<"to_approve" | "waiting_on_supplier" | "waiting_on_us" | "at_risk",
               { value: number; delta: number; series: number[] /* 8 weekly points, oldest first */ }>,
  suppliers_waiting_on_us: number,
  approve_now: FollowUp[],              // top 5
  at_risk_week: LineRow[],              // top 8, next 5 wd
  waiting_on_supplier: (LineRow & { waiting_wd: number })[] }   // oldest first, max 10
```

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

### `GET /followups?as_of&status=to_approve|sent`
```ts
type FollowUp = {
  id: string; status: "to_approve" | "sent";
  trigger: "no_confirmation" | "promise_after_need" | "no_reply" | "need_date_near" | "high_risk_confirmed" | "overdue_no_news";
  trigger_label: string;          // e.g. "No reply for 3 wd"
  line: LineLite; language: "it" | "en";
  subject: string; body: string;
  facts: { po: string; line: string; item: string; qty: number; need_date: string; last_promise: string | null };
  created_on: string;             // date the trigger fired
  thread: { email_id: number; sent_at: string; direction: string; summary: string | null }[];  // context, newest last, max 5
};
```
Phase 0.5: `to_approve` = **preview** candidates from simple rules (the tested engine is
Phase 2; approvals persist from Phase 3). `sent` = Innova's outbound emails in the 20 wd up to as_of.

### `GET /inbox?as_of`
Supplier emails waiting for an Innova answer (last message in the thread is from the
supplier and is a question / proposal / partial delivery / anticipation), grouped by line:
`{ as_of, items: { line: LineLite; thread_id: string; since: string; age_wd: number;
  emails: { email_id; sent_at; event_type; summary: string | null }[];
  suggested_reply: { language: "it" | "en"; body: string } }[] }`

### `GET /suppliers?as_of`
```ts
type SupplierRow = SupplierRef & {
  open_lines: number; at_risk: number; received_lines: number;
  late_rate: number | null;                 // share received > 7 days after need date, received by as_of
  median_reply_wd: number | null;           // Innova email -> supplier reply
  confirmation_lag_wd: number | null;       // order -> first confirmation
  warning_lead_wd: number | null;           // median wd between delay notice and the old promise
  revised_promise_reliability: number | null; // share of revised promises met within 7 days
};
```
### `GET /suppliers/{account}?as_of`
`SupplierRow & { trend: { week: string; late_rate: number | null; received: number }[] /* 12 weeks */,
  reasons: { category: string; count: number }[], open_line_items: LineRow[] }`  (`open_lines` stays the count from SupplierRow)

### `GET /search?q&as_of`
`{ lines: LineLite[] (≤8), suppliers: SupplierRef[] (≤5), items: ItemRef[] (≤5) }`

### `GET /settings/overview?as_of` (admin screens)
`{ thresholds: { no_confirmation_wd: 3, no_reply_wd: 2, need_date_near_wd: 5, overdue_no_news_days: 5, high_risk_score: 70, max_per_supplier_week: 3 },
   preview_last_week: Record<trigger, number>, do_not_chase: SupplierRef[], holidays: string[] /* current year */,
   users: { id, email, display_name, role, is_active }[] }`
