/** Zod mirror of docs/reference/ui-api-contract.md "Impact events (#11)". Screens import only these types. */
import { z } from "zod";

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);

/** Display text in both UI languages, written by the agent next to an English machine string. */
export const Localized = z.object({ it: z.string(), en: z.string() });
export type Localized = z.infer<typeof Localized>;

export const SOURCES = ["announced", "predicted"] as const;
export const Source = z.enum(SOURCES);
export type Source = z.infer<typeof Source>;

export const URGENCIES = ["High", "Medium", "Low"] as const;
export const Urgency = z.enum(URGENCIES);
export type Urgency = z.infer<typeof Urgency>;

export const PROPOSALS = ["accept", "ask_partial", "chase_and_reconfirm_customers", "chase"] as const;
export const Proposal = z.enum(PROPOSALS);
export type Proposal = z.infer<typeof Proposal>;

/** Planner groups (16 Nov, plan S10): derived by the agent's code from the event, never by the LLM. */
export const PLANNER_GROUPS = ["late", "confirmed", "open_question"] as const;
export const PlannerGroup = z.enum(PLANNER_GROUPS);
export type PlannerGroup = z.infer<typeof PlannerGroup>;

export const MODES = ["announced", "with_slip"] as const;
export const ArrivalMode = z.enum(MODES);
export type ArrivalMode = z.infer<typeof ArrivalMode>;

export const PLANNER_ACTIONS = ["accept", "edit", "reject"] as const;
export const PlannerAction = z.enum(PLANNER_ACTIONS);
export type PlannerAction = z.infer<typeof PlannerAction>;

export const CustomerLinkSource = z.enum(["mrp", "as_built", "none", "bom", "already_shipped"]);
export type CustomerLinkSource = z.infer<typeof CustomerLinkSource>;

export const PoLineRef = z.object({ a: z.string(), s: z.string(), n: z.string(), r: z.string() });
export type PoLineRef = z.infer<typeof PoLineRef>;

export const RunSummary = z.object({
  as_of: isoDate,
  announced: z.number().int(),
  predicted: z.number().int(),
  link_by_hand: z.number().int(),
  by_urgency: z.record(z.string(), z.number().int()),
  by_proposal: z.record(z.string(), z.number().int()),
  /** items per planner group, every group listed; optional so an older agent still parses */
  by_group: z.record(z.string(), z.number().int()).optional(),
  risk_scoring_date: isoDate.nullable(),
  risk_selection: z.string(),
});
export type RunSummary = z.infer<typeof RunSummary>;

/** The PO line's confirmed promise recorded in our database (`confirmed_promise`, 30 Nov 2026). */
export const PromiseMark = z.object({
  doc_id: z.string(),
  sent_date: isoDate,
  confirmed_date: isoDate.nullable(),
  confirmed_qty: z.number().nullable(),
  source: z.enum(["auto", "planner"]),
  /** the confirmed date is later than the original promise */
  late: z.boolean(),
  /** this item is the delay case made from the confirmation */
  case: z.boolean(),
});
export type PromiseMark = z.infer<typeof PromiseMark>;

export const EventCard = z.object({
  key: z.string(),
  source: Source,
  event_id: z.number().int(),
  /** stable across nights (16 Nov 2026); decisions are keyed by it */
  event_key: z.string().optional(),
  as_of: isoDate,
  po_line: PoLineRef,
  order_code: z.string(),
  item: z.string().nullable(),
  supplier: z.string(),
  urgency: Urgency,
  action: Proposal,
  reason: z.string(),
  priority: z.number(),
  worst_slack: z.number().nullable(),
  customer_lines_hit: z.number().int(),
  customers_hit: z.number().int(),
  prod_orders_hit: z.number().int(),
  short_qty: z.number(),
  partial_qty: z.number().nullable(),
  partial_by: isoDate.nullable(),
  link_by_hand: z.boolean(),
  /** Late / Confirmed / Open question; optional so an older agent still parses */
  group: PlannerGroup.optional(),
  drafted: z.boolean(),
  new_arrival: isoDate.nullable(),
  d_original: isoDate.nullable(),
  delay_days: z.number().int().nullable(),
  p_late: z.number().nullable(),
  expected_slip_days: z.number().nullable(),
  top_reasons: z.array(z.string()).nullable(),
  estimated: z.boolean(),
  /** it/en one-line reason of the proposal (worst link, margin incl. T2); null when nothing is hit */
  reason_line: Localized.nullable().default(null),
  /** supplier reliability from the supplier_history tool: share of received lines > 7 days late */
  supplier_late_share: z.number().nullable().default(null),
  supplier_p80_slip_days: z.number().nullable().default(null),
  supplier_lines: z.number().int().default(0),
  supplier_poor: z.boolean().default(false),
  /** the engine's uncertainty flags; an accept with one is shown "no impact found — check" (29 Nov 2026) */
  uncertainty: z.array(z.string()).default([]),
  /** a delay case made from a recorded confirmation with a later date (30 Nov 2026) */
  from_confirmation: z.boolean().default(false),
  /** the PO line's recorded confirmed promise, if any */
  promise: PromiseMark.nullable().default(null),
});
export type EventCard = z.infer<typeof EventCard>;

export const EventsResponse = z.object({
  as_of: isoDate,
  mode: ArrivalMode,
  summary: RunSummary,
  items: z.array(EventCard),
  /** planner scoping (#12): null = every supplier; else the caller's assignment */
  scope: z.object({ suppliers: z.number().int(), buyer_codes: z.number().int() }).nullable().optional(),
  /** item code -> description (the item reference, `reference/items.parquet`) of the codes shown; empty without it */
  item_descriptions: z.record(z.string(), z.string()).default({}),
});
export type EventsResponse = z.infer<typeof EventsResponse>;

/** Is the day's engine run ready? `computing`: it runs in the agent's background, ask again (#51). */
export const DayStatus = z.object({
  as_of: isoDate,
  mode: ArrivalMode,
  state: z.enum(["ready", "computing", "failed"]),
});
export type DayStatus = z.infer<typeof DayStatus>;

export const EventsMeta = z.object({
  demo_available: z.boolean().default(false),
  export_date: isoDate,
  /** the export's latest business date (nightly packages since 17 Nov 2026) */
  data_through: isoDate.nullable().optional(),
  /** the last day the package holds in full; Today's default day does not use it (yet) */
  last_complete_day: isoDate.optional(),
  /** the last day on or before last_complete_day with an item: the default day of /ui (null: none) */
  last_day_with_items: isoDate.nullable().optional(),
  synthetic: z.boolean(),
  tables: z.array(z.string()),
  risk: z.object({ scored_by: z.string(), selection: z.string() }),
  /** SHOW_EMAIL_TEXT on and an email_bodies table in the package (#12) */
  show_email_text: z.boolean().default(false),
  /** simulation mode on: the configured simulation's id (17 Nov 2026) */
  sim_id: z.string().nullable().optional(),
  /** APP_MODE: a replay on an export (default) or the live package (27 Nov 2026) */
  mode: z.enum(["replay", "live"]).default("replay"),
  /** live mode only: when the package was written, its age in working days, stale feeds */
  live: z
    .object({
      updated_at: z.string(),
      age_workdays: z.number().int(),
      stale_feeds: z.array(z.string()).default([]),
      stale: z.boolean(),
    })
    .nullable()
    .optional(),
});
export type EventsMeta = z.infer<typeof EventsMeta>;

export const ImpactLink = z.object({
  level: z.number().int(),
  need_item: z.string().nullable(),
  demand_source: z.enum(["as_built", "bom"]),
  pa: z.string().nullable(),
  ps: z.string().nullable(),
  pn: z.string().nullable(),
  pr: z.string().nullable(),
  prod_code: z.string().nullable(),
  prod_item: z.string().nullable(),
  qty_needed: z.number().nullable(),
  need_date: isoDate.nullable(),
  cover_base: isoDate.nullable(),
  cover_new: isoDate.nullable(),
  delay_days: z.number().int(),
  d_plan_start: isoDate.nullable(),
  d_plan_end: isoDate.nullable(),
  new_completion: isoDate.nullable(),
  ca: z.string().nullable(),
  cn: z.string().nullable(),
  cr: z.string().nullable(),
  customer: z.string().nullable(),
  customer_due: isoDate.nullable(),
  customer_link_source: CustomerLinkSource.nullable(),
  customer_slack: z.number().nullable(),
  hit: z.boolean(),
  confidence: z.enum(["high", "medium", "low"]).nullable(),
  /** T2 (production end -> shipment) subtracted from customer_slack, and where it came from (#7) */
  t2_days: z.number().int().default(0),
  t2_source: z.enum(["median", "p80", "none"]).default("none"),
  /** the delay and the customer margin in Italian working days (post-parity) */
  delay_working_days: z.number().int().default(0),
  slack_working_days: z.number().int().nullable().default(null),
  /** the linked customer line's value as exported (EUR, no currency conversion) */
  customer_line_value: z.number().nullable().default(null),
});
export type ImpactLink = z.infer<typeof ImpactLink>;

export const LinksResponse = z.object({
  as_of: isoDate,
  mode: ArrivalMode,
  key: z.string(),
  event_id: z.number().int(),
  event_key: z.string().optional(),
  items: z.array(ImpactLink),
  /** links of the event before paging; an older agent sends none */
  total: z.number().int().default(0),
  /** distinct customer lines of all the event's links, and of which late (engine rule): never a page's count */
  customer_lines_total: z.number().int().default(0),
  customer_lines_late: z.number().int().default(0),
  /** item code -> description (the item reference, `reference/items.parquet`) of the codes shown; empty without it */
  item_descriptions: z.record(z.string(), z.string()).default({}),
});

const ArrivalPart = z.object({ on: isoDate, qty: z.number() });
export type ArrivalPart = z.infer<typeof ArrivalPart>;

/** The parts of the run's `DayItem` the detail screen shows (unknown keys are dropped). */
export const EventDetail = z.object({
  key: z.string(),
  source: Source,
  /** the PO line's recorded confirmed promise, if any (30 Nov 2026) */
  promise: PromiseMark.nullable().default(null),
  event_id: z.number().int(),
  /** stable across nights; posted back with a decision or draft use (409 when the route key moved) */
  event_key: z.string(),
  as_of: isoDate,
  event: z.object({
    po_line: PoLineRef,
    item: z.string().nullable(),
    po_supplier: z.string(),
    qty_used: z.number().nullable(),
    po_qty: z.number().nullable(),
    d_original: isoDate.nullable(),
    new_date: isoDate,
    date_kind: z.string(),
    split_status: z.string(),
  }),
  predicted: z
    .object({
      as_of: isoDate,
      p_late: z.number(),
      expected_slip_days: z.number().nullable(),
      top_reasons: z.array(z.string()),
      rank: z.number().int(),
    })
    .nullable(),
  link_confidence: z.enum(["high", "medium", "low"]),
  link_by_hand: z.boolean(),
  /** the supplier_history tool output: lateness on lines received before as_of */
  supplier: z
    .object({
      as_of: isoDate,
      supplier: z.string(),
      n_lines: z.number().int(),
      late_share: z.number().nullable(),
      mean_days_late: z.number().nullable(),
      p80_reslip_days: z.number().nullable(),
      n_reslip_events: z.number().int(),
    })
    .nullable()
    .default(null),
  /** the engine's stock reading of the event item (STOCK_MODE); optional so an older agent still parses */
  supply: z
    .object({
      stock: z.number().nullable(),
      stock_known: z.boolean(),
      stock_on_hand: z.number().nullable().default(null),
      stock_overdue_qty: z.number().nullable().default(null),
      stock_day: isoDate.nullable().default(null),
      /** ok / negative (counted as 0) / unknown_<why>; null = the engine does not read stock */
      stock_note: z.string().nullable().default(null),
    })
    .optional(),
  arrival: z.object({
    mode: ArrivalMode,
    d_original: isoDate.nullable(),
    arrivals: z.array(ArrivalPart),
    delay_days: z.number().int().nullable(),
    shift_days: z.number().int(),
    estimated: z.boolean(),
  }),
  impact: z.object({
    summary: z.object({
      demands: z.number().int(),
      demands_hit: z.number().int(),
      prod_orders_hit: z.number().int(),
      customer_lines_hit: z.number().int(),
      customers_hit: z.number().int(),
      short_qty: z.number(),
      worst_slack: z.number().nullable(),
      max_delay_days: z.number().nullable(),
      max_delay_working_days: z.number().int().default(0),
      /** sum of the positive line values of the distinct late customer lines; null = unknown */
      value_customers_late: z.number().nullable().default(null),
      /** PO line value x delayed qty / ordered qty; null = unknown */
      value_po_delayed: z.number().nullable().default(null),
      /** what the engine gave to the demands (our estimate); null = unknown or STOCK_MODE=off */
      stock_qty: z.number().nullable().default(null),
      stock_on_hand: z.number().nullable().default(null),
      stock_overdue_qty: z.number().nullable().default(null),
      stock_day: isoDate.nullable().default(null),
      stock_note: z.string().nullable().default(null),
      /** comma-separated uncertainty flags; null = none (29 Nov 2026) */
      uncertainty: z.string().nullable().default(null),
    }),
  }),
  proposal: z.object({
    action: Proposal,
    urgency: Urgency,
    reason: z.string(),
    partial_qty: z.number().nullable(),
    partial_by: isoDate.nullable(),
    priority: z.number(),
    trace: z.array(z.string()),
  }),
  /** it/en display text of `proposal.reason`, `proposal.trace` and `predicted.top_reasons`. */
  text: z.object({
    reason: Localized,
    /** the proposal's one-line reason (worst link, margin incl. T2); null when nothing is hit */
    reason_line: Localized.nullable().default(null),
    trace: z.array(Localized),
    top_reasons: z.array(Localized).nullable(),
  }),
  draft: z
    .object({
      drafted: z.boolean(),
      refused_reason: z.string().nullable(),
      subject: z.string(),
      body: z.string(),
      source: z.string(),
      draft_only: z.literal(true),
    })
    .nullable(),
  /** item code -> description (the item reference, `reference/items.parquet`) of the codes shown; empty without it */
  item_descriptions: z.record(z.string(), z.string()).default({}),
});
export type EventDetail = z.infer<typeof EventDetail>;

/** The email's text (`email_bodies`): only with SHOW_EMAIL_TEXT on (the agent answers 404 otherwise). */
export const EmailText = z.object({ key: z.string(), email_id: z.string(), body: z.string() });
export type EmailText = z.infer<typeof EmailText>;

/** Cyberplan's proposal per production order of the event (`mrp_moves` known at as_of), beside our estimate. */
export const MrpProposal = z.object({
  prod_code: z.string(),
  prod_item: z.string().nullable(),
  /** our estimate */
  new_completion: isoDate.nullable(),
  /** Cyberplan's (MRP) proposal: never mixed with our estimate */
  mrp_due: isoDate,
  mrp_start: isoDate.nullable(),
  mrp_qty: z.number().nullable(),
  mrp_exported_on: isoDate,
});
export const MrpResponse = z.object({
  as_of: isoDate,
  key: z.string(),
  event_key: z.string(),
  orders: z.number().int(),
  with_proposal: z.number().int(),
  items: z.array(MrpProposal),
});
export type MrpResponse = z.infer<typeof MrpResponse>;

export const DecisionResponse = z.object({
  entry_id: z.number().int(),
  logged_at: z.string(),
  event_id: z.number().int(),
  event_key: z.string().optional(),
  proposal: Proposal,
});
export type DecisionResponse = z.infer<typeof DecisionResponse>;

// ---------------------------------------------------------------- supplier draft (#12 step 4)
export const DRAFT_LANGUAGES = ["it", "en"] as const;
export const SupplierDraft = z.object({
  key: z.string(),
  event_id: z.number().int(),
  event_key: z.string().optional(),
  as_of: z.string(),
  action: Proposal,
  language: z.enum(DRAFT_LANGUAGES),
  supplier_language: z.string().nullable().optional(),
  drafted: z.boolean(),
  refused_reason: z.string().nullable(),
  subject: z.string(),
  body: z.string(),
  source: z.enum(["llm", "template", "none"]),
  fallback_reason: z.string().nullable(),
  draft_only: z.literal(true),
});
export type SupplierDraft = z.infer<typeof SupplierDraft>;

export const DraftUseResponse = z.object({ entry_id: z.number().int(), kind: z.enum(["draft_copied", "draft_opened"]) });
export type DraftUseResponse = z.infer<typeof DraftUseResponse>;

export const DecisionEntry = z.object({
  id: z.number().int(),
  at: z.string(),
  actor: z.string(),
  planner_action: z.string(),
  reason: z.string(),
  proposal: z.string(),
  /** the simulation the decision was recorded in; null/absent = live (17 Nov 2026) */
  sim_id: z.string().nullable().optional(),
});
export type DecisionEntry = z.infer<typeof DecisionEntry>;

export const DecisionsResponse = z.object({
  as_of: isoDate,
  key: z.string(),
  event_id: z.number().int(),
  items: z.array(DecisionEntry),
  /** decisions under this key logged on another PO line (a re-link moved it): not this item's (16 Nov 2026) */
  stale_items: z.array(DecisionEntry).optional(),
});

// ---------------------------------------------------------------- assistant panel
export const ASSISTANT_KINDS = ["why", "what_if", "customers", "unknown"] as const;
export const AssistantKind = z.enum(ASSISTANT_KINDS);
export type AssistantKind = z.infer<typeof AssistantKind>;

export const WhatIfInput = z.object({
  date: isoDate,
  qty: z.number().positive().optional(),
  fraction: z.number().positive().max(1).optional(),
});
export type WhatIfInput = z.infer<typeof WhatIfInput>;

export const AssistantAnswer = z.object({
  kind: AssistantKind,
  text: z.string(),
  language: z.enum(["it", "en"]),
  tools_called: z.array(z.object({ name: z.string(), input: z.record(z.string(), z.unknown()) })),
  numbers_ok: z.boolean(),
  facts: z.record(z.string(), z.union([z.string(), z.number(), z.null()])),
  as_of: isoDate,
  key: z.string(),
  estimated: z.boolean(),
  /** "llm" = the model loop answered; "rules" = the templates (default, or the model's fallback). */
  source: z.enum(["rules", "llm"]),
  fallback_reason: z.string().nullable().default(null),
  model: z.string().nullable().default(null),
});
export type AssistantAnswer = z.infer<typeof AssistantAnswer>;

// ---------------------------------------------------------------- customer deliveries at risk (B6)
export const CONFIDENCES = ["high", "medium", "low"] as const;

/** One delay item that reaches a customer line (`GET /ui/customer-impact`). */
export const CustomerLineItem = z.object({
  key: z.string(),
  event_key: z.string(),
  source: Source,
  order_code: z.string(),
  supplier: z.string(),
  urgency: Urgency,
  late: z.boolean(),
  estimated: z.boolean(),
  link_by_hand: z.boolean(),
});

/** The day's engine links grouped by customer line; every date and margin is our estimate. */
export const CustomerLine = z.object({
  ca: z.string().nullable(),
  cn: z.string(),
  cr: z.string().nullable(),
  customer: z.string().nullable(),
  customer_due: isoDate.nullable(),
  new_completion: isoDate.nullable(),
  worst_slack: z.number().nullable(),
  late: z.boolean(),
  confidence: z.enum(CONFIDENCES).nullable(),
  estimated: z.boolean(),
  link_by_hand: z.boolean(),
  links: z.number().int(),
  items: z.array(CustomerLineItem),
});
export type CustomerLine = z.infer<typeof CustomerLine>;

export const CustomerImpactResponse = z.object({
  as_of: isoDate,
  mode: ArrivalMode,
  total: z.number().int(),
  late: z.number().int(),
  items: z.array(CustomerLine),
  scope: z.object({ suppliers: z.number().int(), buyer_codes: z.number().int() }).nullable().optional(),
});
export type CustomerImpactResponse = z.infer<typeof CustomerImpactResponse>;

// ---------------------------------------------------------------- Supplier follow-up tabs (24 Nov 2026)
/** The latest planner action on each decided item of the day (`GET /ui/day-decisions`). */
export const DayDecisionsResponse = z.object({
  as_of: isoDate,
  items: z.array(z.object({ key: z.string(), event_key: z.string(), planner_action: z.string() })),
});
export type DayDecisionsResponse = z.infer<typeof DayDecisionsResponse>;

// ---------------------------------------------------------------- Supplier analysis (24 Nov 2026)
/** Per supplier account, what was known at as_of (`GET /ui/suppliers`); no final-value date read. */
export const SupplierRow = z.object({
  supplier: z.string(),
  score: z.number().int().nullable(),
  trend: z.number().int().nullable(),
  lines: z.number().int(),
  open_lines: z.number().int(),
  received: z.number().int(),
  on_time_share: z.number().nullable(),
  mean_days_late: z.number().nullable(),
  at_risk: z.number().int(),
  delay_emails: z.number().int(),
  delay_emails_90d: z.number().int(),
  items: z.array(
    z.object({
      item: z.string(),
      description: z.string().nullable(),
      lines: z.number().int(),
      received: z.number().int(),
      on_time_share: z.number().nullable(),
    }),
  ),
  reason: Localized,
});
export type SupplierRow = z.infer<typeof SupplierRow>;

export const SuppliersResponse = z.object({ as_of: isoDate, total: z.number().int(), items: z.array(SupplierRow) });
export type SuppliersResponse = z.infer<typeof SuppliersResponse>;

// ---------------------------------------------------------------- Confirmations list (#53, 24 Nov 2026)
/** The confirmation flow (30 Nov 2026): what the list shows per document. */
export const CONFIRMATION_STATUSES = ["confirmed_auto", "confirmed_planner", "mismatched", "matched", "to_check", "ignored"] as const;
export const ConfirmationStatus = z.enum(CONFIRMATION_STATUSES);
/** What the supplier confirmed for one PO line. */
export const PromiseValue = z.object({
  line_no: z.number().int(),
  confirmed_qty: z.number().nullable(),
  confirmed_date: isoDate.nullable(),
  deliveries: z.number().int().nullable(),
});
/** The newest action on the document in our `confirmed_promise` table (none once undone). */
export const ConfirmationRecorded = z.object({
  state: z.enum(["confirmed", "ignored"]),
  source: z.enum(["auto", "planner"]),
  at: z.string(),
  reason: z.string().nullable(),
  lines: z.array(PromiseValue),
});
/** The planner's actions on a confirmation (one audit row per write; nothing is sent or written to the ERP). */
export const CONFIRMATION_ACTIONS = ["record", "undo", "ignore"] as const;
export type ConfirmationAction = (typeof CONFIRMATION_ACTIONS)[number];
export const ConfirmationActionResponse = z.object({
  id: z.string(),
  action: z.enum(CONFIRMATION_ACTIONS),
  changed: z.boolean(),
  status: ConfirmationStatus,
  recorded: ConfirmationRecorded.nullable(),
  entry_id: z.number().int().nullable(),
});
export type ConfirmationActionResponse = z.infer<typeof ConfirmationActionResponse>;

/** One supplier order confirmation checked against its PO by the nightly (`GET /ui/confirmations`). */
export const ConfirmationRow = z.object({
  id: z.string(),
  sent_date: isoDate,
  section: z.enum(["mismatched", "matched", "to_check"]),
  reason: z.string().nullable(),
  po_number: z.string().nullable(),
  supplier: z.string().nullable(),
  verdict: z.string().nullable(),
  severity: z.string().nullable(),
  fields: z.array(z.string()),
  differences: z.array(
    z.object({
      field: z.string(),
      kind: z.string(),
      severity: z.string(),
      po_line_no: z.array(z.number().int()),
      po_value: z.string(),
      confirmed_value: z.string(),
      delta: z.string(),
      days_late: z.number().int().nullable(),
    }),
  ),
  n_ok: z.number().int().nullable(),
  n_unknown: z.number().int().nullable(),
  notes: z.array(z.string()),
  /** the section, or what was recorded on the document (30 Nov 2026) */
  status: ConfirmationStatus.optional(),
  recorded: ConfirmationRecorded.nullable().default(null),
  /** what "Record supplier's values" would write */
  values: z.array(PromiseValue).default([]),
  can_record: z.boolean().default(false),
});
export type ConfirmationRow = z.infer<typeof ConfirmationRow>;

export const ConfirmationsResponse = z.object({
  as_of: isoDate,
  available: z.boolean(),
  check_version: z.string(),
  counts: z.object({ mismatched: z.number().int(), matched: z.number().int(), to_check: z.number().int() }),
  status_counts: z.record(ConfirmationStatus, z.number().int()).optional(),
  /** CONFIRMATIONS_AUTO_RECORD */
  auto_record: z.boolean().default(true),
  not_confirmation: z.number().int(),
  items: z.array(ConfirmationRow),
});
export type ConfirmationsResponse = z.infer<typeof ConfirmationsResponse>;

// ---------------------------------------------------------------- confirmation reply (27 Nov 2026)
export const REPLY_ASKS = ["which_order", "check_lines", "correct_quantity", "correct_price", "partial_by_date", "keep_original_date", "accept"] as const;

/** The suggested reply of one confirmation (`GET /ui/confirmations/{id}/reply`): the deterministic plan and its draft. */
export const ConfirmationReply = z.object({
  id: z.string(),
  as_of: isoDate,
  sent_date: isoDate,
  section: z.enum(["mismatched", "matched", "to_check"]),
  po_number: z.string().nullable(),
  language: z.enum(DRAFT_LANGUAGES),
  supplier_language: z.string().nullable(),
  plan: z.object({
    id: z.string(),
    po_number: z.string().nullable(),
    replyable: z.boolean(),
    not_replyable: z.string().nullable(),
    asks: z.array(
      z.object({
        ask: z.enum(REPLY_ASKS),
        kind: z.string(),
        po_line_no: z.array(z.number().int()),
        po_value: z.string(),
        confirmed_value: z.string(),
        partial_qty: z.number().nullable(),
        partial_by: isoDate.nullable(),
        latest_by: isoDate.nullable(),
      }),
    ),
    urgency: Urgency,
    why: z.array(z.object({ rule: z.string(), it: z.string(), en: z.string() })),
    impacts: z.array(
      z.object({
        line_no: z.number().int(),
        action: z.string(),
        urgency: Urgency,
        prod_orders_hit: z.number().int(),
        customer_lines_hit: z.number().int(),
        worst_slack: z.number().nullable(),
        partial_qty: z.number().nullable(),
        partial_by: isoDate.nullable(),
        latest_by: isoDate.nullable(),
      }),
    ),
  }),
  draft: z
    .object({
      language: z.enum(DRAFT_LANGUAGES),
      drafted: z.boolean(),
      refused_reason: z.string().nullable(),
      subject: z.string(),
      body: z.string(),
      source: z.enum(["llm", "template", "none"]),
      fallback_reason: z.string().nullable(),
      draft_only: z.literal(true),
    })
    .nullable(),
});
export type ConfirmationReply = z.infer<typeof ConfirmationReply>;

/** What the planner did with a confirmation reply (one audit row each; the tool sends nothing). */
export const REPLY_USES = ["reply_copied", "reply_opened", "reply_sent"] as const;
export const ReplyUseResponse = z.object({ entry_id: z.number().int(), kind: z.enum(REPLY_USES) });
export type ReplyUseResponse = z.infer<typeof ReplyUseResponse>;

/** The mail listener's processed delay / confirmation emails, for the UI's "New" marks. */
export const Arrival = z.object({
  email_id: z.string(),
  kind: z.enum(["delay", "confirmation"]),
  received_at: z.string(),
  sent_date: isoDate.nullable(),
  n_events: z.number().int(),
  n_documents: z.number().int(),
});
export const ArrivalsResponse = z.object({ as_of: isoDate, available: z.boolean(), items: z.array(Arrival) });
export type ArrivalsResponse = z.infer<typeof ArrivalsResponse>;
