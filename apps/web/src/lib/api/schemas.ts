/** Zod mirror of docs/ui-api-contract.md. Screens import only these types. */
import { z } from "zod";

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const isoDateTime = z.string();

export const STATES = [
  "ordered",
  "awaiting_confirmation",
  "confirmed_on_time",
  "confirmed_late",
  "at_risk",
  "overdue",
  "shipped",
  "received",
  "cancelled",
] as const;
export const State = z.enum(STATES);
export type State = z.infer<typeof State>;

export const ThreadState = z.enum(["waiting_on_supplier", "waiting_on_innova", "closed", "none"]);
export const Confidence = z.enum(["high", "medium", "low"]);
export type Confidence = z.infer<typeof Confidence>;
export const Direction = z.enum(["supplier_to_innova", "innova_to_supplier", "other"]);

export const SupplierRef = z.object({ account: z.string(), name: z.string().nullable(), group: z.string() });
export type SupplierRef = z.infer<typeof SupplierRef>;
export const ItemRef = z.object({ code: z.string(), description: z.string().nullable() });
export type ItemRef = z.infer<typeof ItemRef>;

export const RISK_REASONS = [
  "promise_after_need",
  "promise_slipped",
  "no_confirmation",
  "overdue",
  "need_date_near",
  "supplier_history",
  "model_score",
] as const;
export const Risk = z.object({
  score: z.number().nullable(),
  reasons: z.array(z.object({ code: z.enum(RISK_REASONS), text: z.string() })),
});
export type Risk = z.infer<typeof Risk>;

export const PromiseInfo = z.object({
  date: isoDate.nullable(),
  source: z.enum(["email", "erp"]).nullable(),
  known_on: isoDate.nullable(),
  previous: isoDate.nullable(),
});
export type PromiseInfo = z.infer<typeof PromiseInfo>;

export const LineRow = z.object({
  key: z.string(),
  display: z.string(),
  a: z.string(),
  s: z.string(),
  n: z.string(),
  r: z.string(),
  order_code: z.string(),
  supplier: SupplierRef,
  item: ItemRef,
  qty: z.number(),
  d_order: isoDate,
  need_date: isoDate,
  need_wd: z.number(),
  promise: PromiseInfo,
  gap_wd: z.number().nullable(),
  state: State,
  risk: Risk,
  downstream: z.object({
    prod_orders: z.number(),
    customer_lines: z.number(),
    earliest_customer_due: isoDate.nullable().optional(),
  }),
  last_email: z
    .object({ email_id: z.number(), sent_at: isoDateTime, direction: Direction, summary: z.string().nullable() })
    .nullable(),
  thread: z.object({ state: ThreadState, since: isoDate.nullable() }),
});
export type LineRow = z.infer<typeof LineRow>;

export const LineLite = LineRow.pick({
  key: true,
  display: true,
  supplier: true,
  item: true,
  qty: true,
  need_date: true,
  state: true,
});
export type LineLite = z.infer<typeof LineLite>;

export const TRIGGERS = [
  "no_confirmation",
  "promise_after_need",
  "no_reply",
  "need_date_near",
  "high_risk_confirmed",
  "overdue_no_news",
] as const;
export const FollowUp = z.object({
  id: z.string(),
  status: z.enum(["to_approve", "sent"]),
  trigger: z.enum(TRIGGERS),
  trigger_label: z.string(),
  line: LineLite,
  language: z.enum(["it", "en"]),
  subject: z.string(),
  body: z.string(),
  facts: z.object({
    po: z.string(),
    line: z.string(),
    item: z.string(),
    qty: z.number(),
    need_date: isoDate,
    last_promise: isoDate.nullable(),
  }),
  created_on: isoDate,
  thread: z.array(
    z.object({ email_id: z.number(), sent_at: isoDateTime, direction: z.string(), summary: z.string().nullable() }),
  ),
  stage: z.enum(["first", "reminder_1", "reminder_2", "escalate_to_planner"]).default("first"),
  priority: z.number().default(0),
});
export type FollowUp = z.infer<typeof FollowUp>;

export const Meta = z.object({
  today: isoDate,
  data_start: isoDate,
  data_end: isoDate,
  synthetic: z.boolean(),
  demo_real_data: z.boolean().default(false),
  need_date_source: z.string(),
});
export type Meta = z.infer<typeof Meta>;

/** Sidebar badges (agent `/counts`): to_approve and waiting_on_us for one as_of. */
export const Counts = z.object({
  as_of: isoDate,
  followups: z.number().int(),
  inbox: z.number().int(),
});
export type Counts = z.infer<typeof Counts>;

const Kpi = z.object({ value: z.number(), delta: z.number(), series: z.array(z.number()) });
export type Kpi = z.infer<typeof Kpi>;

export const Today = z.object({
  as_of: isoDate,
  greeting: z.object({ weekday: z.string(), date: z.string() }),
  kpis: z.object({ to_approve: Kpi, waiting_on_supplier: Kpi, waiting_on_us: Kpi, at_risk: Kpi }),
  suppliers_waiting_on_us: z.number(),
  approve_now: z.array(FollowUp),
  at_risk_week: z.array(LineRow),
  waiting_on_supplier: z.array(LineRow.extend({ waiting_wd: z.number() })),
});
export type Today = z.infer<typeof Today>;

export const LinesPage = z.object({ as_of: isoDate, total: z.number(), items: z.array(LineRow) });
export type LinesPage = z.infer<typeof LinesPage>;

export const TimelineEntry = z.object({
  id: z.string(),
  at: isoDateTime,
  kind: z.enum(["erp", "email_in", "email_out"]),
  event: z.string(),
  title: z.string(),
  summary: z.string().nullable(),
  confidence: Confidence.nullable(),
  email_id: z.number().nullable(),
});
export type TimelineEntry = z.infer<typeof TimelineEntry>;

export const PromisePoint = z.object({
  date: isoDate,
  known_on: isoDate,
  source: z.enum(["erp", "email"]),
  email_id: z.number().nullable(),
});
export type PromisePoint = z.infer<typeof PromisePoint>;

export const LineDetail = LineRow.extend({
  warehouse: z.string().nullable(),
  price: z.number().nullable(),
  received_on: isoDate.nullable(),
  promises: z.array(PromisePoint),
  timeline: z.array(TimelineEntry),
  downstream_detail: z.object({
    prod_orders: z.array(
      z.object({ prod_order: z.string(), product: z.string(), d_needed: isoDate, prod_due: isoDate.nullable() }),
    ),
    customer_lines: z.array(
      z.object({
        customer_line: z.string(),
        customer: z.string(),
        d_requested: isoDate.nullable(),
        d_confirmed: isoDate.nullable(),
      }),
    ),
  }),
  followups: z.array(FollowUp),
});
export type LineDetail = z.infer<typeof LineDetail>;

export const EmailBody = z.object({
  email_id: z.number(),
  sent_at: isoDateTime,
  direction: z.string(),
  subject: z.string(),
  body: z.string(),
  sender_tag: z.string().nullable(),
});
export type EmailBody = z.infer<typeof EmailBody>;

export const FollowUpsPage = z.object({ as_of: isoDate, items: z.array(FollowUp) });

export const InboxItem = z.object({
  line: LineLite,
  thread_id: z.string(),
  since: isoDate,
  age_wd: z.number(),
  emails: z.array(
    z.object({ email_id: z.number(), sent_at: isoDateTime, event_type: z.string(), summary: z.string().nullable() }),
  ),
  suggested_reply: z.object({ language: z.enum(["it", "en"]), body: z.string() }),
});
export type InboxItem = z.infer<typeof InboxItem>;
export const InboxPage = z.object({ as_of: isoDate, items: z.array(InboxItem) });

export const SupplierRow = SupplierRef.extend({
  customer_deliveries_affected: z.number().default(0),
  open_lines: z.number(),
  at_risk: z.number(),
  received_lines: z.number(),
  late_rate: z.number().nullable(),
  median_reply_wd: z.number().nullable(),
  confirmation_lag_wd: z.number().nullable(),
  warning_lead_wd: z.number().nullable(),
  revised_promise_reliability: z.number().nullable(),
});
export type SupplierRow = z.infer<typeof SupplierRow>;
export const SuppliersPage = z.object({ as_of: isoDate, items: z.array(SupplierRow) });

export const SupplierDetail = SupplierRow.extend({
  trend: z.array(z.object({ week: isoDate, late_rate: z.number().nullable(), received: z.number() })),
  reasons: z.array(z.object({ category: z.string(), count: z.number() })),
  open_line_items: z.array(LineRow),
});
export type SupplierDetail = z.infer<typeof SupplierDetail>;

export const SearchResult = z.object({
  lines: z.array(LineLite),
  suppliers: z.array(SupplierRef),
  items: z.array(ItemRef),
});
export type SearchResult = z.infer<typeof SearchResult>;

export const SettingsOverview = z.object({
  thresholds: z.object({
    no_confirmation_wd: z.number(),
    no_reply_wd: z.number(),
    need_date_near_wd: z.number(),
    overdue_no_news_days: z.number(),
    high_risk_score: z.number(),
    max_per_supplier_week: z.number(),
  }),
  preview_last_week: z.record(z.string(), z.number()),
  do_not_chase: z.array(SupplierRef),
  holidays: z.array(isoDate),
  users: z.array(
    z.object({
      id: z.number(),
      email: z.string(),
      display_name: z.string(),
      role: z.string(),
      is_active: z.boolean(),
    }),
  ),
});
export type SettingsOverview = z.infer<typeof SettingsOverview>;

export const Health = z.object({
  status: z.enum(["ok", "degraded"]),
  version: z.string(),
  db: z.object({ ok: z.boolean(), detail: z.string() }),
  llm: z.object({ reachable: z.boolean(), model: z.string(), model_available: z.boolean(), detail: z.string() }),
  last_import: z.object({ finished_at: z.string().nullable(), job_id: z.number().nullable() }).nullable(),
});
export type Health = z.infer<typeof Health>;

/** Reverse impact view: a customer line waiting on PO lines at risk. */
export const CustomerDelivery = z.object({
  customer_line: z.string(),
  customer: SupplierRef,
  due: isoDate.nullable(),
  product: z.string(),
  lines_at_risk: z.number(),
  worst_state: State,
  worst_gap_wd: z.number().nullable(),
  lines: z.array(LineLite),
});
export type CustomerDelivery = z.infer<typeof CustomerDelivery>;
export const CustomerDeliveriesPage = z.object({ as_of: isoDate, total: z.number(), items: z.array(CustomerDelivery) });

export const PlannersPage = z.object({ items: z.array(z.object({ id: z.number(), name: z.string() })) });

// Supplier assignments for planner scoping (#12): GET/PUT /ui/admin/assignments
export const AssignedUser = z.object({
  id: z.number().int(),
  display_name: z.string(),
  email: z.string(),
  role: z.string(),
  scoped: z.boolean(),
  suppliers: z.array(z.string()),
  buyer_codes: z.array(z.string()),
});
export type AssignedUser = z.infer<typeof AssignedUser>;

export const Assignments = z.object({
  role_model: z.enum(["legacy", "v2"]),
  scoping: z.boolean(),
  users: z.array(AssignedUser),
  supplier_accounts: z.array(z.string()),
  buyer_codes: z.array(z.string()),
});
export type Assignments = z.infer<typeof Assignments>;
