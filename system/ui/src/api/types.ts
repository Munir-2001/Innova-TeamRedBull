/**
 * The fields of the /api/ui responses this app renders. Hand-written (no shared build with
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

export type Me = {
  name: string;
  role: string;
  capabilities: string[];
  scoped: boolean;
  locale: Lang;
  /** the day to open on: given by the server, never the browser clock */
  default_as_of: string;
  max_as_of: string;
  export_date: string;
  last_complete_day: string | null;
  synthetic: boolean;
  sim: { id: string; day: string } | null;
};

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
};

export type EventsResponse = {
  as_of: string;
  mode: Mode;
  summary: RunSummary;
  items: EventCard[];
  scope?: { suppliers: number; buyer_codes: number } | null;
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

export type LinksResponse = { key: string; items: ImpactLink[]; total: number };

export type StockNote = string | null;

export type EventDetail = {
  key: string;
  source: Source;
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
