// Iadi's view types (her API_CONTRACT.md), which her pages render. In this app they are built by
// the adapter in src/api/adapt.ts from the engine's /api/ui/* answers (src/api/engine.ts), never
// fetched as such. Fields the engine has no data for are optional here and hidden on screen,
// never invented; `live` carries the engine item behind a view (marks, key, decision, detail).
//
// Text the planner reads is `Text`: either a plain string, or { en, it } so the IT / EN switch can
// show it in both languages.
import type { EventDetail, LinksResponse, PromiseMark, Proposal, Source } from "./engine";
import type { UncertaintyFlag } from "./uncertainty";

export type Lang = "en" | "it";
export type Bi = { en: string; it: string };
export type Text = string | Bi;

// =================================================================== urgency
// One scale for the whole app. In Supplier follow-up "high" is shown as "Urgent".
//   critical — the supplier says it cannot meet the agreed date and production / customer orders will be hit
//   high     — a customer delivery would be late if nothing changes (or the confirmation is wrong); not settled yet
//   medium   — production is affected or the buffer is nearly used up, but customer dates still hold
//   low      — stock and buffer days absorb it, or it has been corrected; kept for the record
export type Urgency = "critical" | "high" | "medium" | "low";

// =================================================================== ERP-shaped records
// Field names follow the Innova ERP (movord / testord / artico / giacenze / Cyberplan exports).

/** A purchase-order line (movord, mo_tipork = 'O'). */
export type PoLineRef = {
  /** "4471/10" (numord/riga). */
  po_line: string;
  /** ERP document key: "O" + year + 8 digits + " /" + line (display only). */
  erp_doc: string;
  /** artico.ar_codart */
  item: string;
  /** artico.ar_descr */
  description: string;
  qty: number | null;
  uom: string;
  /** movord.mo_datconsor: the date agreed when the PO was placed. */
  agreed_date: string;
  /** The date the supplier now gives (or the current movord.mo_datcons). */
  new_date: string;
  note?: Text;
};

/** Stock on hand (giacenze: ad_codart, ad_magaz, ad_esist). */
export type StockRow = {
  item: string;
  warehouse: string;
  on_hand: number;
  /** What the stock covers, in words. */
  covers: Text;
};

/** A production order (movord mo_tipork = 'H', Cyberplan ORDER_MOD/NEW). */
export type ProductionRow = {
  /** "H" + year + 8 digits + " /" + line (display only). */
  order: string;
  /** Finished item (ITEM_CODE) and description. */
  item: string;
  description: string;
  qty?: number;
  /** STDATE */
  start?: string;
  /** WORKCENTER */
  workcenter?: string;
  /** Live: planned completion (d_original of the order) and our estimate of the new one. */
  planned_end?: string | null;
  new_completion?: string | null;
  /** Live: the customer lines this order delivers to (the tree draws them under the order). */
  customers?: CustomerRow[];
  /** What it consumes from the delayed supply, e.g. "120 × N318420A · 240 × N318455A". */
  needs: string;
  status: "ok" | "tight" | "late";
  note: Text;
};

/** A customer-order line (movord mo_tipork = 'R', testord td_codcli). */
export type CustomerRow = {
  /** "R" + year + 8 digits + " /" + line (display only). */
  order: string;
  customer: string;
  /** td_codcli */
  account?: string;
  item: string;
  qty?: number;
  /** Customer due date (mo_datcons on the R line). */
  due: string;
  /** Our estimate after the delay; equal to `due` when it holds. */
  expected: string;
  status: "ok" | "late";
  value_eur?: number;
  /** Live: the engine's margin in days (due − new completion), our estimate. */
  slack?: number | null;
};

/** The full chain behind an urgency level: supplier delay → components → production → customers. */
export type ImpactAnalysis = {
  components: PoLineRef[];
  stock: StockRow[];
  production: ProductionRow[];
  customers: CustomerRow[];
  /** Production buffer in days between the supply arriving and the first production need. */
  buffer?: { before: number; after: number };
  /** Plain-language walk through the chain, one sentence per step. */
  steps: { title: Text; text: Text }[];
  /** How stock and buffer days set the urgency. */
  urgency_reason: Text;
};

export type UrgencyChange = { from: Urgency; to: Urgency; at: string; reason: Text };

// =================================================================== order confirmations

export type ThreadStatus =
  | "pending"
  | "processing"
  | "error"
  | "needs_review"
  /** A mismatch the supplier has since corrected. Stays in Mismatched (Low) until the planner confirms it. */
  | "corrected"
  | "awaiting_supplier"
  | "matched"
  | "confirmed"
  | "empty";

export type Severity = Urgency | "info" | null;

export type ThreadSummary = {
  id: string;
  supplier: string;
  supplier_id: string;
  supplier_account: string | null;
  po_number: number | null;
  po_year: number | null;
  po_series?: string;
  confirmation_number: string | null;
  status: ThreadStatus;
  severity: Severity;
  /** Earlier urgency levels, oldest first, e.g. High before it became Low. */
  urgency_history: UrgencyChange[];
  headline: Text;
  mismatch_count: number;
  line_count: number;
  check_count: number;
  difference_value: number | null;
  last_email_date: string | null;
  last_email_direction: "received" | "sent" | null;
  email_count: number;
  error: string | null;
  has_next_email: boolean;
  first_email_date: string | null;
  confirmed_at: string | null;
  /** How it ended, for the history: matched first time, corrected by the supplier, accepted with a new date. */
  outcome: "matched" | "corrected" | "accepted_late" | null;
  had_mismatch: boolean;
  confirmed_value_text: string | null;
  has_prices: boolean | null;
};

export type MailItem = {
  id: string;
  direction: "received" | "sent";
  from: string;
  to: string;
  cc?: string;
  date: string;
  /** Language the email was written in. */
  lang: Lang;
  subject: Text;
  /** { en, it }: the original plus a translation. */
  body: Text;
  attachments: string[];
  simulated?: boolean;
  edited?: boolean;
};

export type Mismatch = {
  id: string;
  kind: "price" | "date" | "quantity" | "extra_line" | "missing_line" | "wrong_item" | "po_not_found";
  severity: Exclude<Severity, null>;
  title: Text;
  detail: Text;
  po_value?: string;
  confirmed_value?: string;
  delta?: Text;
  impact_eur?: number;
  days_late?: number;
  quote?: string;
};

export type CheckField = "quantity" | "unit_price" | "delivery_date" | "item_code";

export type Check = {
  /** Item code on the confirmation line. */
  item: string;
  po_line_no: number;
  field: CheckField;
  po_value: string;
  confirmed_value: string;
  status: "ok" | "mismatch" | "unknown" | "info";
  delta: Text;
  conf_index?: number;
};

export type ConfirmationLine = {
  supplier_item_code: string;
  customer_item_code: string;
  description: string;
  uom: string;
  quantity: number;
  unit_price: number;
  discount_pct?: number;
  delivery_date: string;
  pdf_values?: Record<string, unknown>;
  unverified?: string[];
  email_quotes?: string[];
};

export type TraceQuery = {
  sql: string;
  row_count: number;
  elapsed_ms: number;
  columns: string[];
  rows: Record<string, unknown>[];
};

export type TraceStep = {
  step: number;
  tool: string;
  args: Record<string, unknown>;
  adhoc: boolean;
  summary: Text;
  error: string | null;
  details?: string[];
  queries: TraceQuery[];
};

export type SupplierContactCard = { name: string; role: Text; phone: string; mobile?: string; email: string; hours?: Text };

export type Review = {
  headline: Text;
  summary: Text;
  issue_notes: { mismatch_id: string; explanation: Text }[];
  recommendation: Text;
  reply_needed: boolean;
  /** Language of the reply draft (the supplier's language). */
  reply_lang: Lang;
  reply_subject: Text;
  reply_body: Text;
  /** Why this urgency level, in plain words. */
  urgency_reason?: Text;
  /** "call" adds a Call supplier button with the contact card and the lines at stake. */
  escalation?: "call";
  contact?: SupplierContactCard;
  /** Production and customer orders hit when the supplier cannot deliver (critical cases). */
  impact?: { production: ProductionRow[]; customers: CustomerRow[] };
  caveats?: Text[];
};

export type Comparison = {
  verdict: "matched" | "mismatch";
  po: Record<string, unknown> | null;
  po_lines: Record<string, unknown>[];
  confirmation_lines: ConfirmationLine[];
  checks: Check[];
  mismatches: Mismatch[];
  notes: Text[];
  totals: {
    po_value: number;
    confirmed_value: number;
    difference: number;
    po_value_text: string;
    confirmed_value_text: string;
    difference_text: string;
    has_prices: boolean;
    complete: boolean;
  };
  rule: Text;
};

export type Analysis = {
  id: string;
  trigger_email_id: string;
  status: "running" | "done" | "error";
  provider: string;
  model: string;
  started_at: string;
  elapsed_s?: number;
  error?: string;
  verdict?: "matched" | "mismatch";
  severity?: Severity;
  usage?: { llm_calls: number; input_tokens: number; output_tokens: number };
  extraction?: {
    supplier_name: string;
    confirmation_number?: string;
    confirmation_date?: string;
    po_reference_as_printed: string;
    po_number: number;
    lines: ConfirmationLine[];
    email_updates: { field: string; new_value: string; quote: string }[];
  } | null;
  comparison?: Comparison | null;
  review?: Review | null;
  trace?: TraceStep[];
};

export type ThreadDetail = ThreadSummary & {
  emails: MailItem[];
  analysis: Analysis | null;
  last_good_analysis: Analysis | null;
  view_ddl: string;
  /** Every confirmation document in the thread, oldest first (the last one is the current version). */
  documents: { name: string; number: string; date: string; corrected: boolean }[];
};

export type Health = {
  provider: string;
  model: string;
  api_key_present: boolean;
  db_ok: boolean;
  db_dir: string;
  threads: number;
  adhoc_sql: boolean;
  /** Only the mock sets this. The real backend may leave it out. */
  mock?: boolean;
};

// =================================================================== supplier follow-up (delays)

export type CaseStatus = "todo" | "waiting" | "resolved";
/** Follow-up priority: "high" is shown as "Urgent". */
export type Priority = "high" | "medium" | "low";

export type Email = {
  direction: "received" | "sent";
  from: string;
  to: string;
  cc?: string;
  /** ISO timestamp. */
  date: string;
  /** Language the email was written in. */
  lang: Lang;
  subject: Bi;
  /** The original (body[lang]) plus a translation. */
  body: Bi;
  /** The planner changed the suggested text before sending. */
  edited?: boolean;
};

/** A suggested reply the planner can edit before marking it as sent. */
export type DraftEmail = {
  to: string;
  cc?: string;
  lang: Lang;
  subject: Bi;
  body: Bi;
};

export type SupplierReliability = {
  on_time_pct: number | null;
  delays_12m?: number;
  last_delay?: Text;
  confirmations_ok_pct?: number;
  verdict: Text;
  /** Live: received lines behind the share, and the usual re-slip (p80 days). */
  lines?: number;
  p80_reslip_days?: number | null;
};

export type SupplierCase = {
  id: string;
  supplier_id: string;
  supplier: string;
  initials: string;
  status: CaseStatus;
  priority: Priority;
  title: Bi;
  why: Bi;
  /** ISO timestamp of the last change. */
  time: string;
  action: Bi;
  emails: Email[];
  analysis: ImpactAnalysis;
  recommendation?: { action: Bi; why: Bi; email?: DraftEmail };
  decision?: Bi;
  urgency_history: { priority: Priority; at: string; reason: Bi }[];
  reliability?: SupplierReliability;
  contact?: SupplierContactCard;
  resolved_note?: Bi;
  /** True when a scripted supplier answer is waiting for "Time pass". */
  has_next_email: boolean;
  /** The at-risk row this case feeds (GET /api/risk/orders), if any. */
  risk_id?: string;
  /** True when nothing is left to do but resolve. */
  ready_to_resolve?: boolean;
  /** Customer orders still late in this case (shown before resolving). */
  open_risks?: string[];
  live?: LiveCase;
};

/** The planner's latest decision of the day on the item (the append-only audit log). */
export type PlannerDecision = "accept" | "edit" | "reject";

/** The engine item behind a case, with the marks the live app must keep on screen. */
export type LiveCase = {
  key: string;
  event_key: string;
  source: Source;
  order_code: string;
  item: string | null;
  description: string | null;
  proposal: Proposal;
  /** "our estimate" on the card when the engine says so */
  estimated: boolean;
  /** the email → PO link is not high confidence: shown, marked, never drafted */
  link_by_hand: boolean;
  /** the engine's uncertainty flags (empty = none): shown as a mark with its reason */
  uncertainty: UncertaintyFlag[];
  /** the PO line's recorded confirmed promise (a delay case made from it, or a confirmed line) */
  promise: PromiseMark | null;
  customer_lines_hit: number;
  prod_orders_hit: number;
  decision: PlannerDecision | null;
  /** the event and its links, only on the opened case (getCase) */
  detail?: EventDetail;
  links?: LinksResponse;
};

// =================================================================== orders at risk
// Built from what is actually known: supplier emails (delay notices, order confirmations) and date
// changes already recorded in the ERP (movord.mo_datcons later than mo_datconsor). No prediction.

export type RiskSource = "email" | "confirmation" | "erp" | "model";

export type RiskEvidence = { source: RiskSource; date: string; text: Bi; quote?: string };

export type RiskOrder = {
  id: string;
  po_line: string;
  erp_doc: string;
  supplier_id: string;
  supplier: string;
  item: string;
  description: string;
  qty: number | null;
  required: string | null;
  expected: string | null;
  slip_days: number | null;
  urgency: Urgency;
  source: RiskSource;
  why: Bi;
  evidence: RiskEvidence[];
  affects: { production: ProductionRow[]; customers: CustomerRow[] };
  value_at_risk_eur?: number;
  /** Production buffer in days, before and after the delay. */
  buffer?: { before: number; after: number };
  next_step: Bi;
  /** Where "Open" goes: a follow-up case id or "confirmations:<thread id>". */
  link?: string;
  chased: boolean;
  live?: { key: string; priority: number; p_late: number | null; estimated: boolean; link_by_hand: boolean; customer_lines_hit: number; prod_orders_hit: number; delay_days: number | null };
};

export type RiskOverview = {
  as_of: string;
  orders: RiskOrder[];
  /** Lines that were at risk and have been fixed, with the reason. */
  cleared?: { id: string; po_line: string; supplier: string; reason: Bi }[];
};

// =================================================================== suppliers

export type SupplierScore = {
  id: string;
  name: string;
  initials: string;
  country?: string;
  category?: Bi;
  /** null: too few received lines to score */
  score: number | null;
  trend: number | null;
  /** Score per month, oldest first (12 points). */
  history?: number[];
  on_time_pct: number | null;
  avg_delay_days: number | null;
  confirmation_accuracy_pct?: number;
  response_hours?: number;
  open_po_lines: number;
  lines_at_risk: number;
  orders_analysed: number;
  reason: Bi;
  breakdown?: { key: "on_time" | "confirmations" | "response"; points: number; max: number }[];
  products: { code: string; name: string; deliveries: number; otd_pct: number | null }[];
  /** Live: PO lines ordered by the day, and delay emails (all, last 90 days). */
  lines?: number;
  delay_emails?: number;
  delay_emails_90d?: number;
};

export type SupplierContact = { name: string; role: Bi; email: string; phone: string; language: Bi };

export type SupplierOpenLine = {
  po_line: string;
  item: string;
  description: string;
  qty: string;
  due: string;
  status: "on_track" | "at_risk" | "late" | "unconfirmed" | "confirmed";
  note?: Bi;
};

export type SupplierDetail = SupplierScore & {
  account: string;
  legal_name: string;
  city: string;
  address: string;
  website: string;
  supplier_since: number;
  payment_terms: Bi;
  incoterms: string;
  lead_time_days: number;
  spend_ytd_eur: number;
  open_po_value_eur: number;
  share_of_category_pct: number;
  contacts: SupplierContact[];
  open_lines: SupplierOpenLine[];
};

// =================================================================== assistant

export type ChatMessage = { role: "user" | "assistant"; content: string };

export type ChatAction = { label: string; page: string; target?: string };

export type ChatReply = {
  reply: string;
  suggestions: string[];
  actions: ChatAction[];
  sources: string[];
};

// =================================================================== simulation

export type SimulateResult = {
  delivered: { thread_id: string; subject: Text; from: string }[];
};

// =================================================================== notifications

export type NotificationKind = "email" | "mismatch" | "match" | "supplier_reply" | "risk" | "info";

export type AppNotification = {
  id: string;
  /** ISO timestamp. */
  at: string;
  kind: NotificationKind;
  title: Text;
  body: Text;
  /** Important ones play the chime and show a toast. */
  important: boolean;
  link?: { page: string; target?: string };
};
