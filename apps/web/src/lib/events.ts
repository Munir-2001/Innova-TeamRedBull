/** Pure helpers for Today and the delay event detail (impact events API, #11/#12). */
import {
  MODES,
  URGENCIES,
  type ArrivalMode,
  type CustomerLinkSource,
  type EventCard,
  type ImpactLink,
  type PlannerAction,
  type Proposal,
  type Source,
  type Urgency,
} from "@/lib/api/events";
import type { Tone } from "@/lib/state";

// ---------------------------------------------------------------- labels and badges
export const PROPOSAL_LABEL: Record<Proposal, string> = {
  accept: "accept",
  ask_partial: "ask partial",
  chase_and_reconfirm_customers: "chase + reconfirm",
  chase: "chase",
};

export function proposalLabel(action: Proposal): string {
  return PROPOSAL_LABEL[action];
}

function isKeyOf<T extends object>(map: T, value: string): value is Extract<keyof T, string> {
  return Object.hasOwn(map, value);
}

/** Labels for values read back from the audit log (plain strings): unknown values pass through. */
export function anyProposalLabel(value: string): string {
  return isKeyOf(PROPOSAL_LABEL, value) ? PROPOSAL_LABEL[value] : value;
}

export function anyPlannerActionLabel(value: string): string {
  return isKeyOf(PLANNER_ACTION_LABEL, value) ? PLANNER_ACTION_LABEL[value] : value;
}

export const URGENCY_TONE: Record<Urgency, Tone> = { High: "late", Medium: "risk", Low: "idle" };

export const SOURCE_LABEL: Record<Source, string> = { announced: "Announced", predicted: "Predicted" };

export const LINK_SOURCE_LABEL: Record<CustomerLinkSource, string> = {
  mrp: "MRP pegging",
  as_built: "as-built",
  bom: "BOM",
  none: "no customer link",
  already_shipped: "already shipped",
};

export const MODE_LABEL: Record<ArrivalMode, string> = { announced: "Announced", with_slip: "With slip" };

export const PLANNER_ACTION_LABEL: Record<PlannerAction, string> = { accept: "Accept", edit: "Edit", reject: "Reject" };

/** Source badge text: announced is the supplier's date; predicted is always our estimate. */
export function sourceBadge(card: Pick<EventCard, "source" | "p_late">): { label: string; detail: string | null } {
  if (card.source === "announced") return { label: SOURCE_LABEL.announced, detail: null };
  const p = card.p_late === null ? null : `p_late ${formatPercent(card.p_late)}`;
  return { label: SOURCE_LABEL.predicted, detail: p ? `${p} · our estimate` : "our estimate" };
}

export function formatPercent(p: number): string {
  return `${Math.round(p * 100)}%`;
}

/** Days with a sign; whole numbers stay whole ("−3 d", "+1.5 d"). */
export function formatDays(days: number): string {
  const abs = Math.abs(days);
  const text = Number.isInteger(abs) ? String(abs) : abs.toFixed(1);
  if (days === 0) return "0 d";
  return `${days < 0 ? "−" : "+"}${text} d`;
}

/** Customer slack: negative = late. */
export function slackText(slack: number | null): { text: string; late: boolean } {
  if (slack === null) return { text: "—", late: false };
  if (slack < 0) {
    const n = Math.abs(slack);
    const days = Number.isInteger(n) ? String(n) : n.toFixed(1);
    return { text: `late by ${days} ${n === 1 ? "day" : "days"}`, late: true };
  }
  return { text: `${formatDays(slack)} margin`, late: false };
}

/** Worst margin of a card: null means no customer line is late. */
export function marginText(worst: number | null): string {
  return worst === null ? "no customer late" : formatDays(worst);
}

/** PO line display code: `O` + year + 8-digit number + ` /` + line (display only). */
export function poLineCode(po: { a: string; n: string; r: string }): string {
  const n = /^\d+$/.test(po.n) ? po.n.padStart(8, "0") : po.n;
  return `O${po.a}${n} /${po.r}`;
}

/** Customer order line display code: `R` + year + 8-digit number + ` /` + line. */
export function customerCode(ca: string | null, cn: string | null, cr: string | null): string | null {
  if (!ca || !cn) return null;
  const n = /^\d+$/.test(cn) ? cn.padStart(8, "0") : cn;
  return `R${ca}${n} /${cr ?? ""}`;
}

// ---------------------------------------------------------------- filters (URL)
export const SOURCE_FILTERS = ["all", "announced", "predicted"] as const;
export type SourceFilter = (typeof SOURCE_FILTERS)[number];
export type TodayFilters = { source: SourceFilter; mode: ArrivalMode; urgency: Urgency[] };

type Raw = Record<string, string | string[] | undefined>;

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export function parseTodayFilters(raw: Raw): TodayFilters {
  const source = first(raw.source);
  const mode = first(raw.mode);
  const urgencyRaw = raw.urgency;
  const urgencyList = Array.isArray(urgencyRaw) ? urgencyRaw : urgencyRaw ? [urgencyRaw] : [];
  return {
    source: (SOURCE_FILTERS as readonly string[]).includes(source ?? "") ? (source as SourceFilter) : "all",
    mode: (MODES as readonly string[]).includes(mode ?? "") ? (mode as ArrivalMode) : "announced",
    urgency: URGENCIES.filter((u) => urgencyList.includes(u)),
  };
}

/** Keep the API's ranking; drop what the urgency filter excludes (empty = all). */
export function filterByUrgency<T extends { urgency: Urgency }>(items: readonly T[], urgency: readonly Urgency[]): T[] {
  return urgency.length ? items.filter((i) => urgency.includes(i.urgency)) : [...items];
}

/** Valid item key: `announced-<id>` or `predicted-<id>`. */
export function isEventKey(key: string): boolean {
  return /^(announced|predicted)-\d{1,12}$/.test(key);
}

/** Query string for an event detail link that keeps the mode (as_of is added by withAsOf). */
export function eventHref(key: string, mode: ArrivalMode): string {
  return mode === "announced" ? `/events/${key}` : `/events/${key}?mode=${mode}`;
}

// ---------------------------------------------------------------- impact tree
export type ImpactNode = { id: string; link: ImpactLink; children: ImpactNode[] };

/**
 * The impact tree from the flat links: level-1 demands are roots; a level n+1 link hangs
 * under the level-n link whose production item it needs (`need_item` = parent `prod_item`).
 * A link without such a parent becomes a root, so nothing is ever dropped.
 */
export function buildImpactTree(links: readonly ImpactLink[]): ImpactNode[] {
  const nodes = links.map((link, i) => ({ id: `${link.level}-${i}`, link, children: [] as ImpactNode[] }));
  const roots: ImpactNode[] = [];
  for (const node of nodes) {
    const parent =
      node.link.level > 1
        ? nodes.find(
            (p) => p.link.level === node.link.level - 1 && p.link.prod_item !== null && p.link.prod_item === node.link.need_item,
          )
        : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  return roots;
}

export function countNodes(nodes: readonly ImpactNode[]): number {
  return nodes.reduce((n, node) => n + 1 + countNodes(node.children), 0);
}

// ---------------------------------------------------------------- decision
export const REASON_MAX = 500;

/** Reject and edit need a reason; accept may go without. Returns an error message or null. */
export function decisionError(action: PlannerAction, reason: string): string | null {
  const text = reason.trim();
  if (text.length > REASON_MAX) return `Keep the reason under ${REASON_MAX} characters`;
  if (action !== "accept" && !text) return `A reason is required to ${action}`;
  return null;
}
