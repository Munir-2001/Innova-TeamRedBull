/** Pure helpers for Today and the delay event detail (impact events API, #11/#12). */
import {
  MODES,
  PLANNER_GROUPS,
  URGENCIES,
  type ArrivalMode,
  type CustomerLinkSource,
  type EventCard,
  type ImpactLink,
  type Localized,
  type PlannerAction,
  type PlannerGroup,
  type Proposal,
  type Source,
  type Urgency,
} from "@/lib/api/events";
import { formatDayCount, formatNumber, formatPercent, formatSignedDays } from "@/lib/format";
import { hasMessage, type T } from "@/lib/i18n/translate";
import type { Tone } from "@/lib/state";

// ---------------------------------------------------------------- labels and badges
// Machine values come from the API unchanged; their labels live in the dictionaries (i18n).
export function proposalLabel(action: Proposal, t: T): string {
  return t(`proposal.${action}`);
}

/** Labels for values read back from the audit log (plain strings): unknown values pass through. */
export function anyProposalLabel(value: string, t: T): string {
  const key = `proposal.${value}`;
  return hasMessage(key) ? t(key) : value;
}

export function anyPlannerActionLabel(value: string, t: T): string {
  const key = `plannerAction.${value}`;
  return hasMessage(key) ? t(key) : value;
}

export function urgencyLabel(urgency: Urgency, t: T): string {
  return t(`urgency.${urgency}`);
}

export function plannerActionLabel(action: PlannerAction, t: T): string {
  return t(`plannerAction.${action}`);
}

export function plannerGroupLabel(group: PlannerGroup, t: T): string {
  return t(`group.${group}`);
}

export function modeLabel(mode: ArrivalMode, t: T): string {
  return t(`mode.${mode}`);
}

export function sourceLabel(source: Source, t: T): string {
  return t(`source.${source}`);
}

export function linkSourceLabel(source: CustomerLinkSource, t: T): string {
  return t(`linkSource.${source}`);
}

export function confidenceLabel(confidence: "high" | "medium" | "low", t: T): string {
  return t(`confidence.${confidence}`);
}

export function demandSourceLabel(source: ImpactLink["demand_source"], t: T): string {
  return t(`demandSource.${source}`);
}

/** The agent's display text in the UI language (the English machine string stays in the API). */
export function localized(text: Localized, t: T): string {
  return text[t.locale];
}

export const URGENCY_TONE: Record<Urgency, Tone> = { High: "late", Medium: "risk", Low: "idle" };

export const GROUP_TONE: Record<PlannerGroup, Tone> = { late: "late", confirmed: "ok", open_question: "wait" };

/** Source badge text: announced is the supplier's date; predicted is always our estimate. */
export function sourceBadge(card: Pick<EventCard, "source" | "p_late">, t: T): { label: string; detail: string | null } {
  if (card.source === "announced") return { label: sourceLabel("announced", t), detail: null };
  const estimate = t("common.ourEstimate");
  const p = card.p_late === null ? null : t("source.pLate", { p: formatPercent(card.p_late, t.locale) });
  return { label: sourceLabel("predicted", t), detail: p ? `${p} · ${estimate}` : estimate };
}

/** Customer slack: negative = late. */
export function slackText(slack: number | null, t: T): { text: string; late: boolean } {
  if (slack === null) return { text: "—", late: false };
  if (slack < 0) return { text: t("margin.lateBy", { days: formatDayCount(Math.abs(slack), t.locale) }), late: true };
  return { text: t("margin.margin", { days: formatSignedDays(slack, t.locale) }), late: false };
}

/**
 * The supplier chip of a Today row: "ritardi 28%" / "late 28%", the share of the supplier's
 * received lines that arrived more than 7 days late (supplier_history). Null without history.
 */
export function supplierLateChip(
  card: Pick<EventCard, "supplier_late_share" | "supplier_lines">,
  t: T,
): { text: string; title: string } | null {
  if (card.supplier_late_share === null || card.supplier_lines <= 0) return null;
  const pct = formatPercent(card.supplier_late_share, t.locale);
  return {
    text: t("supplier.lateChip", { pct }),
    title: t("supplier.lateChipTitle", { pct, n: formatNumber(card.supplier_lines, t.locale) }),
  };
}

/** "incl. 2 d to ship (median)": the T2 a link's margin includes; null when none. */
export function t2Text(link: Pick<ImpactLink, "t2_days" | "t2_source">, t: T): string | null {
  if (link.t2_days <= 0 || link.t2_source === "none") return null;
  return t("tree.t2", { days: formatDayCount(link.t2_days, t.locale), source: t(`tree.t2.${link.t2_source}`) });
}

/** Worst margin of a card: null means no customer line is late. */
export function marginText(worst: number | null, t: T): string {
  return worst === null ? t("margin.noCustomerLate") : formatSignedDays(worst, t.locale);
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
export const GROUP_FILTERS = ["all", ...PLANNER_GROUPS] as const;
export type GroupFilter = (typeof GROUP_FILTERS)[number];
export type TodayFilters = {
  source: SourceFilter;
  mode: ArrivalMode;
  urgency: Urgency[];
  linkByHand: boolean;
  group: GroupFilter;
};

/** `link=hand`: only the items whose email → PO link needs a planner check. */
export const LINK_BY_HAND_PARAM = "link";
export const LINK_BY_HAND_VALUE = "hand";

type Raw = Record<string, string | string[] | undefined>;

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export function parseTodayFilters(raw: Raw): TodayFilters {
  const source = first(raw.source);
  const mode = first(raw.mode);
  const group = first(raw.group);
  const urgencyRaw = raw.urgency;
  const urgencyList = Array.isArray(urgencyRaw) ? urgencyRaw : urgencyRaw ? [urgencyRaw] : [];
  return {
    source: (SOURCE_FILTERS as readonly string[]).includes(source ?? "") ? (source as SourceFilter) : "all",
    mode: (MODES as readonly string[]).includes(mode ?? "") ? (mode as ArrivalMode) : "announced",
    urgency: URGENCIES.filter((u) => urgencyList.includes(u)),
    linkByHand: first(raw[LINK_BY_HAND_PARAM]) === LINK_BY_HAND_VALUE,
    group: (GROUP_FILTERS as readonly string[]).includes(group ?? "") ? (group as GroupFilter) : "all",
  };
}

/** Keep the API's ranking; drop what the urgency filter excludes (empty = all). */
export function filterByUrgency<T extends { urgency: Urgency }>(items: readonly T[], urgency: readonly Urgency[]): T[] {
  return urgency.length ? items.filter((i) => urgency.includes(i.urgency)) : [...items];
}

/**
 * Today's list after the urgency, link-by-hand and planner-group filters, in the API's ranking.
 * An item without a group (an agent older than the groups) only shows under "all": it cannot be
 * placed in one, and showing it in every group would make the group counts lie.
 */
export function filterToday<T extends { urgency: Urgency; link_by_hand: boolean; group?: PlannerGroup }>(
  items: readonly T[],
  filters: Pick<TodayFilters, "urgency" | "linkByHand"> & { group?: GroupFilter },
): T[] {
  const group = filters.group ?? "all";
  return filterByUrgency(items, filters.urgency).filter(
    (i) => (!filters.linkByHand || i.link_by_hand) && (group === "all" || i.group === group),
  );
}

// ---------------------------------------------------------------- counters as filters
/** A Today counter that filters the list: source, planner group, one urgency, or link by hand. */
export type TodayCounter =
  | { param: "source"; value: "announced" | "predicted" }
  | { param: "group"; value: PlannerGroup }
  | { param: "urgency"; value: Urgency }
  | { param: typeof LINK_BY_HAND_PARAM; value: typeof LINK_BY_HAND_VALUE };

type Params = Pick<URLSearchParams, "get" | "getAll" | "toString">;

export function counterActive(params: Params, c: TodayCounter): boolean {
  return c.param === "urgency" ? params.getAll("urgency").includes(c.value) : params.get(c.param) === c.value;
}

/** The URL params the Today counters set; "Clear filters" removes them together. */
export const COUNTER_PARAMS = ["source", "group", "urgency", LINK_BY_HAND_PARAM] as const;

/** The query after a click: urgencies toggle in and out; source, group and link toggle on and off. */
export function toggleCounter(params: Params, c: TodayCounter): URLSearchParams {
  const next = new URLSearchParams(params.toString());
  if (c.param === "urgency") {
    const values = next.getAll("urgency");
    const kept = values.includes(c.value) ? values.filter((v) => v !== c.value) : [...values, c.value];
    next.delete("urgency");
    kept.forEach((v) => next.append("urgency", v));
    return next;
  }
  if (next.get(c.param) === c.value) next.delete(c.param);
  else next.set(c.param, c.value);
  return next;
}

/** Predicted rows shown before "Show all": the emails come first, the model's list stays short. */
export const PREDICTED_PREVIEW = 10;

/** Today's two sections, each in the API's ranking: the day's emails, then our predictions. */
export function splitBySource<T extends { source: Source }>(items: readonly T[]): { announced: T[]; predicted: T[] } {
  return {
    announced: items.filter((i) => i.source === "announced"),
    predicted: items.filter((i) => i.source === "predicted"),
  };
}

/**
 * Rows grouped by urgency (High, Medium, Low; empty groups dropped), ranking kept inside a group.
 * `total` is the group's size in `all` (the whole section, default: the rows given), so a collapsed
 * section still says how many rows of that urgency it holds.
 */
export function groupByUrgency<T extends { urgency: Urgency }>(
  items: readonly T[],
  all: readonly T[] = items,
): { urgency: Urgency; items: T[]; total: number }[] {
  return URGENCIES.map((urgency) => ({
    urgency,
    items: items.filter((i) => i.urgency === urgency),
    total: all.filter((i) => i.urgency === urgency).length,
  })).filter((g) => g.items.length > 0);
}

/** Group header: "Alta · 26 (10 mostrate)" when part of the group is hidden, else "Alta · 26". */
export function groupHeader(label: string, shown: number, total: number, t: T): string {
  return shown < total ? t("today.groupPartial", { label, total, shown }) : `${label} · ${total}`;
}

/** Valid item key: `announced-<id>` or `predicted-<id>`. */
export function isEventKey(key: string): boolean {
  return /^(announced|predicted)-\d{1,12}$/.test(key);
}

/**
 * The last complete day to offer on an empty Today (a link, not a new default day): only when the
 * day shows nothing at all and lies after the package's last complete day.
 */
export function lastCompleteDay(total: number, asOf: string, lastComplete: string | undefined): string | null {
  return !total && lastComplete && lastComplete < asOf ? lastComplete : null;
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

/**
 * The message for a decision the agent refused: 404 the item left the day's list; 409 the route
 * key names another event since a data update (the page is stale); anything else a retry.
 */
export function decisionFailure(status: number, t: T): string {
  if (status === 404) return t("decision.gone");
  if (status === 409) return t("decision.changed");
  return t("decision.saveFailed");
}

/** Reject and edit need a reason; accept may go without. Returns an error message or null. */
export function decisionError(action: PlannerAction, reason: string, t: T): string | null {
  const text = reason.trim();
  if (text.length > REASON_MAX) return t("decision.tooLong", { max: REASON_MAX });
  if (action !== "accept" && !text) return t(action === "edit" ? "decision.reasonEdit" : "decision.reasonReject");
  return null;
}
