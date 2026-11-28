/** Hand-written test objects with invented codes: no real value, no copy of an API response. */
import type { Connections, DayDecisions, DecisionEntry, EventCard, EventDetail, EventsResponse, ImpactLink, Me, SupplierDraft, SupplierRow } from "../api/engine";

export const DAY = "2025-06-16";

export function makeMe(over: Partial<Me> = {}): Me {
  return {
    name: "Test Planner",
    role: "planner",
    capabilities: ["act_on_events", "approve_drafts", "export", "view_customers"],
    screens: ["today", "orders", "event", "suppliers", "customers"],
    can_move_clock: false,
    scoped: false,
    locale: "en",
    default_as_of: DAY,
    max_as_of: "2025-12-31",
    export_date: "2025-12-31",
    last_complete_day: "2025-12-30",
    synthetic: true,
    sim: null,
    ...over,
  };
}

export function makeCard(n: number, over: Partial<EventCard> = {}): EventCard {
  return {
    key: `announced-${n}`,
    source: "announced",
    event_key: `ek-${n}`,
    as_of: DAY,
    order_code: `PO-TEST-${n}`,
    item: `ITEM-${n}`,
    supplier: `SUP-${n}`,
    urgency: "High",
    action: "chase_and_reconfirm_customers",
    priority: 100 - n,
    worst_slack: -4,
    customer_lines_hit: 2,
    prod_orders_hit: 3,
    link_by_hand: false,
    group: "late",
    new_arrival: "2025-07-04",
    d_original: "2025-06-20",
    delay_days: 14,
    p_late: null,
    estimated: false,
    reason_line: { it: `motivo ${n}`, en: `reason ${n}` },
    supplier_late_share: 0.25,
    supplier_p80_slip_days: 6,
    supplier_lines: 40,
    supplier_poor: false,
    ...over,
  };
}

export function makeEvents(items: EventCard[], over: Partial<EventsResponse["summary"]> = {}): EventsResponse {
  const count = (pick: (c: EventCard) => string | undefined) =>
    items.reduce<Record<string, number>>((acc, c) => {
      const k = pick(c);
      return k ? { ...acc, [k]: (acc[k] ?? 0) + 1 } : acc;
    }, {});
  return {
    as_of: DAY,
    mode: "announced",
    summary: {
      as_of: DAY,
      announced: items.filter((c) => c.source === "announced").length,
      predicted: items.filter((c) => c.source === "predicted").length,
      link_by_hand: items.filter((c) => c.link_by_hand).length,
      by_urgency: { High: 0, Medium: 0, Low: 0, ...count((c) => c.urgency) },
      by_proposal: count((c) => c.action),
      by_group: { late: 0, confirmed: 0, open_question: 0, ...count((c) => c.group) },
      ...over,
    },
    items,
    scope: null,
  };
}

export function makeLink(n: number, over: Partial<ImpactLink> = {}): ImpactLink {
  return {
    level: 1,
    need_item: `COMP-${n}`,
    demand_source: "as_built",
    prod_code: `PROD-TEST-${n}`,
    prod_item: `FG-${n}`,
    qty_needed: 4,
    need_date: "2025-06-25",
    cover_base: "2025-06-23",
    cover_new: "2025-07-04",
    delay_days: 9,
    d_plan_end: "2025-06-26",
    new_completion: "2025-07-05",
    ca: "2025",
    cn: `C${n}`,
    cr: "1",
    customer: `CUST-${n}`,
    customer_due: "2025-07-01",
    customer_link_source: "mrp",
    customer_slack: -4,
    hit: true,
    confidence: "high",
    ...over,
  };
}

export function makeDetail(over: Partial<EventDetail> = {}): EventDetail {
  return {
    key: "announced-1",
    source: "announced",
    event_key: "ek-1",
    as_of: DAY,
    event: {
      po_line: { a: "2025", s: "A", n: "1", r: "1" },
      item: "ITEM-1",
      po_supplier: "SUP-1",
      qty_used: 10,
      po_qty: 10,
      d_original: "2025-06-20",
      new_date: "2025-07-01",
      date_kind: "ship",
      split_status: "full",
    },
    predicted: null,
    link_confidence: "high",
    link_by_hand: false,
    supplier: { n_lines: 40, late_share: 0.25, p80_reslip_days: 6 },
    supply: { stock_known: false, stock_note: null },
    arrival: { mode: "announced", d_original: "2025-06-20", arrivals: [{ on: "2025-07-04", qty: 10 }], delay_days: 14, shift_days: 3, estimated: true },
    impact: {
      summary: { demands: 3, demands_hit: 2, prod_orders_hit: 2, customer_lines_hit: 1, customers_hit: 1, short_qty: 4, worst_slack: -4, max_delay_days: 9, stock_note: null },
    },
    proposal: {
      action: "chase_and_reconfirm_customers",
      urgency: "High",
      partial_qty: null,
      partial_by: null,
      priority: 12.5,
      trace: ["customer lines late: 1 -> High", "action from reference proposal: chase_and_reconfirm_customers"],
    },
    text: {
      reason: { it: "Una riga cliente andrebbe in ritardo.", en: "1 customer line would ship late." },
      reason_line: null,
      trace: [
        { it: "1 riga cliente in ritardo → Alta", en: "1 customer line late → High" },
        { it: "azione dalla proposta di riferimento", en: "action from the reference proposal" },
      ],
    },
    ...over,
  };
}

/** A detail whose trace carries the API's stock line, as the agent sends it. */
export function withStock(note: string, machine: string, text: { it: string; en: string }, known = true): Partial<EventDetail> {
  const base = makeDetail();
  return {
    supply: { stock_known: known, stock_note: note },
    impact: { summary: { ...base.impact.summary, stock_note: note } },
    proposal: { ...base.proposal, trace: [base.proposal.trace[0], machine, base.proposal.trace[1]] },
    text: { ...base.text, trace: [base.text.trace[0], text, base.text.trace[1]] },
  };
}

export function makeDraft(over: Partial<SupplierDraft> = {}): SupplierDraft {
  return { key: "announced-1", language: "en", drafted: true, refused_reason: null, subject: "Test subject", body: "Test body of the draft.", source: "template", ...over };
}

export function makeDecision(id: number, over: Partial<DecisionEntry> = {}): DecisionEntry {
  return { id, at: "2025-06-16T10:00:00+00:00", actor: "planner@e2e.example", planner_action: "accept", reason: "", proposal: "chase", ...over };
}

/** The day's latest decisions: `[key, action]` pairs. */
export function makeDecided(...rows: [string, string][]): DayDecisions {
  return { as_of: DAY, items: rows.map(([key, planner_action]) => ({ key, event_key: `ek-${key.split("-")[1]}`, planner_action })) };
}

export function makeSupplierRow(n: number, over: Partial<SupplierRow> = {}): SupplierRow {
  return {
    supplier: `SUP-${n}`,
    score: 90 - n,
    trend: n % 2 ? 3 : -2,
    lines: 40,
    open_lines: 10 + n,
    received: 30,
    on_time_share: (90 - n) / 100,
    mean_days_late: 1.5,
    at_risk: n,
    delay_emails: 4,
    delay_emails_90d: 2,
    items: [{ item: `ITEM-${n}`, description: null, lines: 12, received: 10, on_time_share: 0.8 }],
    reason: { en: `reason ${n}`, it: `motivo ${n}` },
    ...over,
  };
}

/** Settings > Connections: an ERP connection that works and a Gmail client saved, not connected. */
export const CONNECTIONS: Connections = {
  configured: true,
  erp: {
    engine: "mssql",
    host: "erp.example.test",
    port: null,
    database: "erpdb",
    username: "readonly",
    tls: true,
    readonly_login: true,
    output_dir: "erp",
    schedule: { enabled: true, hourly_from: "07:00:00", hourly_to: "19:00:00", daily_at: "02:00:00" },
    password_saved: true,
    status: "ok",
    last_tested_at: "2026-11-28T08:00:00Z",
    last_error_class: null,
    updated_at: "2026-11-28T08:00:00Z",
    export_enabled: true,
    unmapped: ["po_lines", "bom_line"],
    last_export: {
      id: 3,
      status: "failed",
      outcome: "unmapped",
      trigger: "manual",
      created_at: "2026-11-28T08:01:00Z",
      started_at: "2026-11-28T08:01:00Z",
      finished_at: "2026-11-28T08:01:01Z",
      counts: {},
      unmapped: ["po_lines"],
      error_class: null,
    },
  },
  gmail: {
    client_id: "1234-abc.apps.googleusercontent.com",
    redirect_uri: "http://localhost:3100/api/connections/gmail/callback",
    client_secret_saved: true,
    connected: false,
    account: null,
    status: "saved",
    connected_at: null,
    last_sync_at: null,
    last_error_class: null,
    scope: "https://www.googleapis.com/auth/gmail.readonly",
  },
};
