/**
 * The adapter between the engine (src/api/engine.ts: what /api/ui/* answers) and Iadi's view
 * types (src/api/types.ts: what her pages render). Pure functions, no I/O: tested on hand-written
 * engine objects. Nothing is computed here that the engine decides (urgency, proposal, impact,
 * margin, lateness): values are renamed and grouped, never re-derived. A field the engine has no
 * data for is left out (value, contacts, stock rows, history), never filled with a guess.
 */
import type {
  DayDecisions,
  Descriptions,
  EventCard,
  EventDetail,
  EventsResponse,
  ImpactLink,
  LinksResponse,
  Localized,
  SupplierRow,
  SuppliersResponse,
  Urgency as EngineUrgency,
} from "./engine";
import type { Bi, CaseStatus, CustomerRow, ImpactAnalysis, PlannerDecision, PoLineRef, Priority, ProductionRow, RiskOrder, RiskOverview, SupplierCase, SupplierScore } from "./types";
import { ui as labels } from "../labels";
import { actionKey, flagsOf } from "./uncertainty";

const PRIORITY: Record<EngineUrgency, Priority> = { High: "high", Medium: "medium", Low: "low" };

/** A label of the app's dictionary in both languages. */
const both = (key: keyof (typeof labels)["en"]): Bi => ({ en: labels.en[key], it: labels.it[key] });
const bi = (text: Localized): Bi => ({ en: text.en, it: text.it });

export function priorityOf(urgency: EngineUrgency): Priority {
  return PRIORITY[urgency];
}

function decisionOf(raw: string | undefined): PlannerDecision | null {
  return raw === "accept" || raw === "edit" || raw === "reject" ? raw : null;
}

/**
 * Her three tabs from the append-only decision log of the day (no new state anywhere):
 * - to do: no decision yet;
 * - waiting: accepted (or edited) a proposal that asks the supplier something: the planner
 *   sent it from their own mailbox, and the answer arrives as a new email (a new item);
 * - resolved: rejected, or accepted a proposal with nothing to ask ("accept").
 */
export function statusOf(decision: PlannerDecision | null, proposal: EventCard["action"]): CaseStatus {
  if (decision === null) return "todo";
  if (decision === "reject") return "resolved";
  return proposal === "accept" ? "resolved" : "waiting";
}

/** Two letters for her avatar circle: the last two characters of the supplier account. */
export function initialsOf(supplier: string): string {
  return supplier.trim().slice(-2).toUpperCase();
}

const describe = (code: string | null | undefined, descriptions?: Descriptions): string | null => (code ? (descriptions?.[code] ?? null) : null);

export function caseFromCard(card: EventCard, decision: PlannerDecision | null, descriptions?: Descriptions): SupplierCase {
  const uncertainty = flagsOf(card.uncertainty);
  const action = both(actionKey(card.action, uncertainty));
  const title = card.reason_line ? bi(card.reason_line) : action;
  return {
    id: card.key,
    supplier_id: card.supplier,
    supplier: card.supplier,
    initials: initialsOf(card.supplier),
    status: statusOf(decision, card.action),
    priority: priorityOf(card.urgency),
    title,
    why: title,
    time: card.as_of,
    action,
    emails: [],
    analysis: { components: [], stock: [], production: [], customers: [], steps: [], urgency_reason: "" },
    urgency_history: [{ priority: priorityOf(card.urgency), at: card.as_of, reason: title }],
    has_next_email: false,
    risk_id: card.key,
    live: {
      key: card.key,
      event_key: card.event_key ?? card.key,
      source: card.source,
      order_code: card.order_code,
      item: card.item,
      description: describe(card.item, descriptions),
      proposal: card.action,
      estimated: card.estimated,
      link_by_hand: card.link_by_hand,
      uncertainty,
      promise: card.promise ?? null,
      customer_lines_hit: card.customer_lines_hit,
      prod_orders_hit: card.prod_orders_hit,
      decision,
    },
  };
}

/** The day's cases in the engine's priority order, each with its tab from the decision log. */
export function casesFrom(events: EventsResponse, decided: DayDecisions): SupplierCase[] {
  const latest = new Map(decided.items.map((row) => [row.key, decisionOf(row.planner_action)]));
  return events.items.map((card) => caseFromCard(card, latest.get(card.key) ?? null, events.item_descriptions));
}

/** A link is late by the engine's one rule: hit, and a negative customer margin. */
export const isLate = (link: ImpactLink): boolean => link.hit && (link.customer_slack ?? 0) < 0;

/** One row per customer line of the links (the tightest margin of its links), late ones first. */
export function customerRows(links: ImpactLink[]): CustomerRow[] {
  const rows = new Map<string, CustomerRow>();
  for (const link of links) {
    if (link.cn === null) continue;
    const order = `${link.ca ?? ""}/${link.cn}/${link.cr ?? ""}`;
    const seen = rows.get(order);
    const slack = seen?.slack == null ? link.customer_slack : link.customer_slack == null ? seen.slack : Math.min(seen.slack, link.customer_slack);
    const late = seen?.status === "late" || isLate(link);
    const expected = [seen?.expected, link.new_completion].filter((d): d is string => !!d).sort().at(-1) ?? "";
    rows.set(order, {
      order,
      customer: link.customer ?? "—",
      item: link.prod_item ?? "—",
      due: link.customer_due ?? "",
      expected,
      status: late ? "late" : "ok",
      slack,
    });
  }
  return [...rows.values()].sort((a, b) => Number(b.status === "late") - Number(a.status === "late") || (a.slack ?? Infinity) - (b.slack ?? Infinity));
}

/** One row per production order of the links, each with the customer lines it delivers to. */
export function productionRows(links: ImpactLink[], descriptions?: Descriptions): ProductionRow[] {
  const orders = new Map<string, ImpactLink[]>();
  for (const link of links) {
    if (!link.prod_code) continue;
    orders.set(link.prod_code, [...(orders.get(link.prod_code) ?? []), link]);
  }
  return [...orders.entries()].map(([order, own]) => {
    const hit = own.some((l) => l.hit);
    const delay = Math.max(0, ...own.map((l) => (l.hit ? l.delay_days : 0)));
    const needs = [...new Set(own.map((l) => `${l.qty_needed ?? "—"} × ${l.need_item ?? "—"}`))].join(" · ");
    const completions = own.map((l) => l.new_completion).filter((d): d is string => !!d).sort();
    return {
      order,
      item: own[0].prod_item ?? "—",
      description: describe(own[0].prod_item, descriptions) ?? "",
      needs,
      status: hit ? "late" : "ok",
      note: hit
        ? { en: `+${delay} days (our estimate)`, it: `+${delay} giorni (nostra stima)` }
        : { en: labels.en.notHit, it: labels.it.notHit },
      planned_end: own[0].d_plan_end,
      new_completion: completions.at(-1) ?? null,
      customers: customerRows(own),
    } satisfies ProductionRow;
  });
}

/** Her impact chain from the engine's event and a page of its links. */
export function analysisFrom(detail: EventDetail, links: ImpactLink[], descriptions?: Descriptions): ImpactAnalysis {
  const { event } = detail;
  const component: PoLineRef = {
    po_line: [event.po_line.a, event.po_line.s, event.po_line.n, event.po_line.r].filter(Boolean).join(" / "),
    erp_doc: [event.po_line.n, event.po_line.r].join("/"),
    item: event.item ?? "—",
    description: describe(event.item, descriptions) ?? "",
    qty: event.qty_used,
    uom: "",
    agreed_date: event.d_original ?? event.new_date,
    new_date: event.new_date,
  };
  return {
    components: [component],
    // stock is the API's own trace line (shown as given), never rows made up here
    stock: [],
    production: productionRows(links, descriptions),
    customers: customerRows(links),
    steps: [],
    urgency_reason: bi(detail.text.reason),
  };
}

/** The opened case: the card's view plus the engine's event and links. */
export function caseFromDetail(base: SupplierCase, detail: EventDetail, links: LinksResponse, shown: number): SupplierCase {
  const descriptions = { ...(detail.item_descriptions ?? {}), ...(links.item_descriptions ?? {}) };
  const page = links.items.slice(0, shown);
  const analysis = analysisFrom(detail, page, descriptions);
  const reason = bi(detail.text.reason);
  const supplier = detail.supplier;
  return {
    ...base,
    why: detail.text.reason_line ? { en: `${reason.en} ${detail.text.reason_line.en}`, it: `${reason.it} ${detail.text.reason_line.it}` } : reason,
    analysis,
    reliability: supplier
      ? {
          on_time_pct: supplier.late_share === null ? null : Math.round((1 - supplier.late_share) * 100),
          lines: supplier.n_lines,
          p80_reslip_days: supplier.p80_reslip_days,
          verdict:
            supplier.late_share === null
              ? { en: "Too few received lines to judge.", it: "Troppe poche righe ricevute per giudicare." }
              : {
                  en: `${Math.round(supplier.late_share * 100)}% of ${supplier.n_lines} received lines arrived more than 7 days late.`,
                  it: `Il ${Math.round(supplier.late_share * 100)}% di ${supplier.n_lines} righe ricevute è arrivato con oltre 7 giorni di ritardo.`,
                },
        }
      : undefined,
    recommendation: { action: both(actionKey(detail.proposal.action, flagsOf(detail.impact.summary.uncertainty))), why: reason },
    open_risks: analysis.customers.filter((c) => c.status === "late").map((c) => c.order),
    live: base.live ? { ...base.live, detail, links } : undefined,
  };
}

const SOURCE = { announced: "email", predicted: "model" } as const;

/** Orders at risk: every item of the day, as her at-risk PO lines (no value: the engine has none). */
export function riskFrom(events: EventsResponse): RiskOverview {
  const descriptions = events.item_descriptions;
  const orders: RiskOrder[] = events.items.map((card) => ({
    id: card.key,
    po_line: card.order_code,
    erp_doc: card.order_code,
    supplier_id: card.supplier,
    supplier: card.supplier,
    item: card.item ?? "—",
    description: describe(card.item, descriptions) ?? "",
    qty: null,
    required: card.d_original,
    expected: card.new_arrival,
    slip_days: card.delay_days,
    urgency: priorityOf(card.urgency),
    source: SOURCE[card.source],
    why: card.reason_line ? bi(card.reason_line) : both(actionKey(card.action, flagsOf(card.uncertainty))),
    evidence: [],
    affects: { production: [], customers: [] },
    next_step: both(actionKey(card.action, flagsOf(card.uncertainty))),
    link: card.key,
    chased: false,
    live: {
      key: card.key,
      priority: card.priority,
      p_late: card.p_late,
      estimated: card.estimated,
      link_by_hand: card.link_by_hand,
      customer_lines_hit: card.customer_lines_hit,
      prod_orders_hit: card.prod_orders_hit,
      delay_days: card.delay_days,
    },
  }));
  return { as_of: events.as_of, orders };
}

const pct = (share: number | null): number | null => (share === null ? null : Math.round(share * 100));

export function supplierFrom(row: SupplierRow): SupplierScore {
  return {
    id: row.supplier,
    name: row.supplier,
    initials: initialsOf(row.supplier),
    score: row.score,
    trend: row.trend,
    on_time_pct: pct(row.on_time_share),
    avg_delay_days: row.mean_days_late === null ? null : Math.round(row.mean_days_late * 10) / 10,
    open_po_lines: row.open_lines,
    lines_at_risk: row.at_risk,
    orders_analysed: row.received,
    reason: bi(row.reason),
    products: row.items.map((i) => ({ code: i.item, name: i.description ?? "", deliveries: i.received, otd_pct: pct(i.on_time_share) })),
    lines: row.lines,
    delay_emails: row.delay_emails,
    delay_emails_90d: row.delay_emails_90d,
  };
}

export function suppliersFrom(response: SuppliersResponse): SupplierScore[] {
  return response.items.map(supplierFrom);
}
