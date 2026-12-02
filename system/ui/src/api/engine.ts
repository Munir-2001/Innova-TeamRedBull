/**
 * The engine's answers: the fields of the /api/ui responses this app reads (Iadi's view types in
 * ./types.ts are built from these by ./adapt.ts). Hand-written (no shared build with
 * system/web: its zod files pull in the `@/` alias and `server-only`); the web's e2e spec runs
 * the real handlers against this app, which catches drift.
 */
export type Lang = "it" | "en";
export type Localized = { it: string; en: string };
export type Urgency = "High" | "Medium" | "Low";
export type Proposal = "accept" | "ask_partial" | "chase_and_reconfirm_customers" | "chase";
export type Source = "announced" | "predicted";
export type PlannerGroup = "late" | "confirmed" | "open_question";
export type Mode = "announced" | "with_slip";
export type PlannerAction = "accept" | "edit" | "reject";
export type Confidence = "high" | "medium" | "low";
export type DraftUse = "draft_copied" | "draft_opened";

/** The app's screens; the server decides which a role may open (`screens`) and enforces it. */
export type Screen = "today" | "orders" | "event" | "suppliers" | "confirmations" | "customers" | "settings";

export type Me = {
  name: string;
  role: string;
  capabilities: string[];
  screens: Screen[];
  /** simulation on and the role may move its clock (admin, mrp_controller) */
  can_move_clock: boolean;
  scoped: boolean;
  locale: Lang;
  /** the day to open on: given by the server, never the browser clock */
  default_as_of: string;
  max_as_of: string;
  export_date: string;
  last_complete_day: string | null;
  synthetic: boolean;
  sim: { id: string; day: string } | null;
  /** APP_MODE on the server: a replay on an export (default) or the live package */
  mode?: "replay" | "live";
  /** live mode only: when the package was written and whether it is out of date */
  live?: { updated_at: string; age_workdays: number; stale_feeds: string[]; stale: boolean } | null;
  /** the email text may be shown (SHOW_EMAIL_TEXT on and email_bodies in the package) */
  show_email_text?: boolean;
  /** absent or true: a data package is open */
  data_available?: true;
};

/** A fresh install before the first ERP export: who is signed in, but no package and no days.
 * Only the shell and Settings (Connections, to run that first export) handle it. */
export type MeWithoutData = Omit<Me, "default_as_of" | "max_as_of" | "export_date" | "data_available"> & {
  data_available: false;
  default_as_of: null;
  max_as_of: null;
  export_date: null;
};

export type MeResponse = Me | MeWithoutData;

export function hasData(me: MeResponse): me is Me {
  return me.data_available !== false;
}

/** Item code -> description from the item reference; absent or empty without it. */
export type Descriptions = Record<string, string>;

export type RunSummary = {
  as_of: string;
  announced: number;
  predicted: number;
  link_by_hand: number;
  by_urgency: Record<string, number>;
  by_proposal: Record<string, number>;
  by_group?: Record<string, number>;
};

export type EventCard = {
  key: string;
  source: Source;
  event_key?: string;
  as_of: string;
  order_code: string;
  item: string | null;
  supplier: string;
  urgency: Urgency;
  action: Proposal;
  priority: number;
  worst_slack: number | null;
  customer_lines_hit: number;
  prod_orders_hit: number;
  link_by_hand: boolean;
  group?: PlannerGroup;
  new_arrival: string | null;
  d_original: string | null;
  delay_days: number | null;
  p_late: number | null;
  estimated: boolean;
  reason_line: Localized | null;
  supplier_late_share: number | null;
  supplier_p80_slip_days: number | null;
  supplier_lines: number;
  supplier_poor: boolean;
  /** uncertainty flags of the engine (need_date_uncertain, mrp_moved, stock_decisive,
   * supply_uncertain, link_uncertain); absent from an older agent. An accept with one is shown
   * "no impact found — check". */
  uncertainty?: string[];
  /** a delay case made from a recorded confirmation with a later date (30 Nov 2026) */
  from_confirmation?: boolean;
  /** the PO line's recorded confirmed promise, if any */
  promise?: PromiseMark | null;
};

/** The PO line's confirmed promise recorded in our database (`confirmed_promise`, 30 Nov 2026). */
export type PromiseMark = {
  doc_id: string;
  sent_date: string;
  confirmed_date: string | null;
  confirmed_qty: number | null;
  source: "auto" | "planner";
  /** the confirmed date is later than the original promise */
  late: boolean;
  /** this item is the delay case made from the confirmation */
  case: boolean;
};

export type EventsResponse = {
  as_of: string;
  mode: Mode;
  summary: RunSummary;
  items: EventCard[];
  scope?: { suppliers: number; buyer_codes: number } | null;
  item_descriptions?: Descriptions;
};

export type ImpactLink = {
  level: number;
  need_item: string | null;
  demand_source: "as_built" | "bom";
  prod_code: string | null;
  prod_item: string | null;
  qty_needed: number | null;
  need_date: string | null;
  cover_base: string | null;
  cover_new: string | null;
  delay_days: number;
  d_plan_end: string | null;
  new_completion: string | null;
  ca: string | null;
  cn: string | null;
  cr: string | null;
  customer: string | null;
  customer_due: string | null;
  customer_link_source: "mrp" | "as_built" | "none" | "bom" | "already_shipped" | null;
  customer_slack: number | null;
  hit: boolean;
  confidence: Confidence | null;
};

export type LinksResponse = {
  key: string;
  items: ImpactLink[];
  total: number;
  /** the server's counts over all the event's links (never a page's); absent from an older agent */
  customer_lines_total?: number;
  customer_lines_late?: number;
  item_descriptions?: Descriptions;
};

/** The email's text, read-only (only while the server's switch is on). */
export type EmailText = { key: string; email_id: string; body: string };

/** Cyberplan's proposal per production order of the event, beside our estimate: two numbers, never mixed. */
export type MrpProposal = {
  prod_code: string;
  prod_item: string | null;
  /** our estimate */
  new_completion: string | null;
  /** Cyberplan (MRP) */
  mrp_due: string;
  mrp_start: string | null;
  mrp_qty: number | null;
  mrp_exported_on: string;
};
export type MrpResponse = { key: string; orders: number; with_proposal: number; items: MrpProposal[] };

export type StockNote = string | null;

export type EventDetail = {
  key: string;
  source: Source;
  /** the PO line's recorded confirmed promise, if any (30 Nov 2026) */
  promise?: PromiseMark | null;
  event_key: string;
  as_of: string;
  event: {
    po_line: { a: string; s: string; n: string; r: string };
    item: string | null;
    po_supplier: string;
    qty_used: number | null;
    po_qty: number | null;
    d_original: string | null;
    new_date: string;
    date_kind: string;
    split_status: string;
  };
  predicted: { p_late: number; expected_slip_days: number | null } | null;
  link_confidence: Confidence;
  link_by_hand: boolean;
  supplier: { n_lines: number; late_share: number | null; p80_reslip_days: number | null } | null;
  /** absent from an older agent: then there is no stock line */
  supply?: { stock_known: boolean; stock_note: StockNote };
  arrival: {
    mode: Mode;
    d_original: string | null;
    arrivals: { on: string; qty: number }[];
    delay_days: number | null;
    shift_days: number;
    estimated: boolean;
  };
  impact: {
    summary: {
      demands: number;
      demands_hit: number;
      prod_orders_hit: number;
      customer_lines_hit: number;
      customers_hit: number;
      short_qty: number;
      worst_slack: number | null;
      max_delay_days: number | null;
      stock_note: StockNote;
      /** PAST_DUE_DEMAND=separate: needs before as_of, never summed with the hit; absent or null otherwise */
      already_short_demands?: number | null;
      /** comma-separated uncertainty flags; null = none */
      uncertainty?: string | null;
      already_short_qty?: number | null;
      /** latest arrival of the delayed quantity that hits no need on or after as_of (our estimate) */
      accept_until?: string | null;
    };
  };
  proposal: {
    action: Proposal;
    urgency: Urgency;
    partial_qty: number | null;
    partial_by: string | null;
    priority: number;
    /** English machine lines; `text.trace` holds the same lines for display, index by index */
    trace: string[];
  };
  text: { reason: Localized; reason_line: Localized | null; trace: Localized[] };
  item_descriptions?: Descriptions;
};

export type DecisionEntry = {
  id: number;
  at: string;
  actor: string;
  planner_action: string;
  reason: string;
  proposal: string;
  sim_id?: string | null;
};

export type DecisionsResponse = { key: string; items: DecisionEntry[] };
export type DecisionResponse = { entry_id: number; logged_at: string };

export type SupplierDraft = {
  key: string;
  language: Lang;
  drafted: boolean;
  refused_reason: string | null;
  subject: string;
  body: string;
  source: "llm" | "template" | "none";
};

export type DraftUseResponse = { entry_id: number; kind: DraftUse };

/** One delay item that reaches a customer line. */
export type CustomerLineItem = {
  key: string;
  event_key: string;
  source: Source;
  order_code: string;
  supplier: string;
  urgency: Urgency;
  late: boolean;
  estimated: boolean;
  link_by_hand: boolean;
};

/** The day's engine links grouped by customer line; every date and margin is our estimate. */
export type CustomerLine = {
  ca: string | null;
  cn: string;
  cr: string | null;
  customer: string | null;
  customer_due: string | null;
  new_completion: string | null;
  worst_slack: number | null;
  late: boolean;
  confidence: Confidence | null;
  estimated: boolean;
  link_by_hand: boolean;
  links: number;
  items: CustomerLineItem[];
};

export type CustomerImpact = {
  as_of: string;
  mode: Mode;
  total: number;
  late: number;
  items: CustomerLine[];
  scope?: { suppliers: number; buyer_codes: number } | null;
};

export type WhatIf = { date: string; qty?: number };

export type AssistantAnswer = {
  kind: "why" | "what_if" | "customers" | "unknown";
  text: string;
  language: Lang;
  tools_called: { name: string; input: Record<string, unknown> }[];
  numbers_ok: boolean;
  facts: Record<string, string | number | null>;
  estimated: boolean;
  source: "rules" | "llm";
  fallback_reason: string | null;
  model: string | null;
};

export type SimDay = {
  day: string;
  events: number;
  announced: number;
  predicted: number;
  high: number;
  medium: number;
  low: number;
  link_by_hand: number;
};

/** `/day-status`: is the day's engine run ready? `computing`: ask again; `failed`: the day's own call says why. */
export type DayStatus = { as_of: string; mode: Mode; state: "ready" | "computing" | "failed" };

export type SimInfo =
  | { enabled: false }
  | { enabled: true; sim_id: string; start: string; end: string; status: string; days_total: number; days_done: number; days: SimDay[]; day: string };

export type AssignedUser = {
  id: number;
  display_name: string;
  email: string;
  role: string;
  scoped: boolean;
  suppliers: string[];
  buyer_codes: string[];
};

export type AdminUsers = {
  role_model: "legacy" | "v2";
  scoping: boolean;
  users: AssignedUser[];
  supplier_accounts: string[];
  buyer_codes: string[];
};

/** Settings > Connections (admin): the ERP database and Gmail. Secrets never come back, only `*_saved`. */
export type ExportSchedule = { enabled: boolean; hourly_from: string | null; hourly_to: string | null; daily_at: string | null };

export type ExportRun = {
  id: number;
  status: string;
  outcome: string | null;
  trigger: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  counts: Record<string, number>;
  unmapped: string[];
  error_class: string | null;
};

export type ErpConnection = {
  engine: "mssql" | "postgresql";
  host: string;
  port: number | null;
  database: string;
  username: string;
  tls: boolean;
  readonly_login: boolean;
  output_dir: string;
  schedule: ExportSchedule;
  password_saved: boolean;
  status: string;
  last_tested_at: string | null;
  last_error_class: string | null;
  updated_at: string | null;
  export_enabled: boolean;
  unmapped: string[];
  last_export: ExportRun | null;
};

export type GmailConnection = {
  client_id: string;
  redirect_uri: string;
  client_secret_saved: boolean;
  connected: boolean;
  account: string | null;
  status: string;
  connected_at: string | null;
  last_sync_at: string | null;
  last_error_class: string | null;
  scope: string;
};

export type Connections = { configured: boolean; erp: ErpConnection; gmail: GmailConnection };

/** What the ERP form sends; an empty password keeps the saved one. */
export type ErpSettings = Omit<ErpConnection, "password_saved" | "status" | "last_tested_at" | "last_error_class" | "updated_at" | "export_enabled" | "unmapped" | "last_export"> & {
  password?: string;
};

export type GmailSettings = { client_id: string; redirect_uri: string; client_secret?: string };

/** The latest planner action per decided item of the day (Supplier follow-up's tabs). */
export type DayDecisions = { as_of: string; items: { key: string; event_key: string; planner_action: string }[] };

/** Supplier analysis: per supplier account, only what was known at the day. */
export type SupplierRow = {
  supplier: string;
  /** on-time share of received lines in percent; null with too few received lines */
  score: number | null;
  /** on-time points, last 90 days minus the 90 before */
  trend: number | null;
  lines: number;
  open_lines: number;
  received: number;
  on_time_share: number | null;
  mean_days_late: number | null;
  at_risk: number;
  delay_emails: number;
  delay_emails_90d: number;
  items: { item: string; description: string | null; lines: number; received: number; on_time_share: number | null }[];
  reason: Localized;
};
export type SuppliersResponse = { as_of: string; total: number; items: SupplierRow[] };

/** Order confirmations checked against the PO by the nightly (`GET /api/ui/confirmations`, #53). */
export type ConfirmationSection = "mismatched" | "matched" | "to_check";
/** quantity | price | date | item | line (a missing or extra line) | po (the order was not found) */
export type ConfirmationField = "quantity" | "price" | "date" | "item" | "line" | "po";

export type ConfirmationDifference = {
  field: ConfirmationField | string;
  kind: string;
  severity: string;
  po_line_no: number[];
  po_value: string;
  confirmed_value: string;
  delta: string;
  days_late: number | null;
};

export type ConfirmationRow = {
  id: string;
  sent_date: string;
  section: ConfirmationSection;
  /** why it was not compared (to_check), a code */
  reason: string | null;
  po_number: string | null;
  supplier: string | null;
  verdict: string | null;
  severity: string | null;
  fields: string[];
  differences: ConfirmationDifference[];
  n_ok: number | null;
  n_unknown: number | null;
  notes: string[];
  /** the section, or what was recorded on the document; absent from an older agent */
  status?: ConfirmationStatus;
  recorded?: ConfirmationRecorded | null;
  /** what "Record supplier's values" would write */
  values?: PromiseValue[];
  can_record?: boolean;
};

/** The confirmation flow (30 Nov 2026): what the list shows per document. */
export type ConfirmationStatus = "confirmed_auto" | "confirmed_planner" | "mismatched" | "matched" | "to_check" | "ignored";
/** What the supplier confirmed for one PO line. */
export type PromiseValue = { line_no: number; confirmed_qty: number | null; confirmed_date: string | null; deliveries: number | null };
/** The newest action on the document in our `confirmed_promise` table (none once undone). */
export type ConfirmationRecorded = {
  state: "confirmed" | "ignored";
  source: "auto" | "planner";
  at: string;
  reason: string | null;
  lines: PromiseValue[];
};
/** The planner's actions on a confirmation: our table and the audit log only, nothing is sent. */
export type ConfirmationAction = "record" | "undo" | "ignore";
export type ConfirmationActionResponse = {
  id: string;
  action: ConfirmationAction;
  /** false: nothing to do (already in that state) */
  changed: boolean;
  status: ConfirmationStatus;
  recorded: ConfirmationRecorded | null;
  entry_id: number | null;
};

export type ConfirmationsResponse = {
  as_of: string;
  /** false: the server has no confirmations store */
  available: boolean;
  check_version: string;
  counts: Record<ConfirmationSection, number>;
  status_counts?: Record<ConfirmationStatus, number>;
  /** CONFIRMATIONS_AUTO_RECORD: matched confirmations are recorded without a planner */
  auto_record?: boolean;
  not_confirmation: number;
  items: ConfirmationRow[];
};

/** What the reply asks the supplier, decided by the server's reply plan. */
export type ReplyAsk = "which_order" | "check_lines" | "correct_quantity" | "correct_price" | "partial_by_date" | "keep_original_date" | "accept";
export type ReplyUse = "reply_copied" | "reply_opened" | "reply_sent";

/** The suggested reply of one confirmation (`GET /api/ui/confirmations/{id}/reply`): plan + draft. */
export type ConfirmationReply = {
  id: string;
  as_of: string;
  sent_date: string;
  section: ConfirmationSection;
  po_number: string | null;
  language: Lang;
  supplier_language: string | null;
  plan: {
    id: string;
    replyable: boolean;
    /** matched | not_compared; null = replyable */
    not_replyable: string | null;
    asks: { ask: ReplyAsk; kind: string; po_line_no: number[]; po_value: string; confirmed_value: string }[];
    urgency: Urgency;
    /** one line per rule that fired, in both languages */
    why: { rule: string; it: string; en: string }[];
  };
  /** null: nothing to reply */
  draft: {
    language: Lang;
    drafted: boolean;
    refused_reason: string | null;
    subject: string;
    body: string;
    source: "llm" | "template" | "none";
    fallback_reason: string | null;
  } | null;
};

export type ReplyUseResponse = { entry_id: number; kind: ReplyUse };

/** The mail listener's processed delay / confirmation emails (`GET /api/ui/arrivals`): our email id and when it arrived. */
export type Arrival = {
  email_id: string;
  kind: "delay" | "confirmation";
  /** the listener's clock, UTC */
  received_at: string;
  sent_date: string | null;
  n_events: number;
  n_documents: number;
};
/** `available: false`: the server runs no mail listener. */
export type ArrivalsResponse = { as_of: string; available: boolean; items: Arrival[] };
