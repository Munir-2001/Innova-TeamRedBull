import { describe, expect, it } from "vitest";

import { EventCard, EventsResponse, ImpactLink, type ImpactLink as Link } from "@/lib/api/events";
import {
  anyPlannerActionLabel,
  anyProposalLabel,
  buildImpactTree,
  COUNTER_PARAMS,
  countNodes,
  confidenceLabel,
  customerCode,
  demandSourceLabel,
  decisionError,
  decisionFailure,
  lastCompleteDay,
  eventHref,
  counterActive,
  filterByUrgency,
  filterToday,
  GROUP_TONE,
  plannerGroupLabel,
  toggleCounter,
  groupByUrgency,
  groupHeader,
  splitBySource,
  isEventKey,
  localized,
  marginText,
  parseTodayFilters,
  poLineCode,
  proposalLabel,
  REASON_MAX,
  slackText,
  sourceBadge,
  URGENCY_TONE,
} from "@/lib/events";
import { formatPercent, formatSignedDays } from "@/lib/format";
import { makeT } from "@/lib/i18n/translate";

const EN = makeT("en");
const IT = makeT("it");

function link(over: Partial<Link>): Link {
  return ImpactLink.parse({
    level: 1,
    need_item: "F900100A",
    demand_source: "as_built",
    pa: "2025",
    ps: "",
    pn: "1",
    pr: "1",
    prod_code: "H202500000001 /1",
    prod_item: "FP1",
    qty_needed: 4,
    need_date: "2025-07-02",
    cover_base: "2025-06-24",
    cover_new: "2025-07-09",
    delay_days: 7,
    d_plan_start: "2025-06-09",
    d_plan_end: "2025-07-03",
    new_completion: "2025-07-10",
    ca: "2025",
    cn: "5361",
    cr: "1",
    customer: "2100101",
    customer_due: "2025-07-09",
    customer_link_source: "mrp",
    customer_slack: -1,
    hit: true,
    confidence: "high",
    ...over,
  });
}

const CARD = {
  key: "predicted-1000002",
  source: "predicted",
  event_id: 1000002,
  as_of: "2025-06-16",
  po_line: { a: "2025", s: "", n: "1370", r: "1" },
  order_code: "O202500001370 /1",
  item: "F900100A",
  supplier: "19019374",
  urgency: "High",
  action: "chase_and_reconfirm_customers",
  reason: "1 customer lines would ship late.",
  priority: 1,
  worst_slack: -1,
  customer_lines_hit: 1,
  customers_hit: 1,
  prod_orders_hit: 2,
  short_qty: 9,
  partial_qty: null,
  partial_by: null,
  link_by_hand: false,
  drafted: true,
  new_arrival: "2025-07-09",
  d_original: "2025-06-24",
  delay_days: 15,
  p_late: 0.589,
  expected_slip_days: 9.5,
  top_reasons: ["supplier_late_share"],
  estimated: true,
};

describe("labels", () => {
  it("maps every proposal, chase_and_reconfirm_customers to 'chase + reconfirm'", () => {
    expect(proposalLabel("chase_and_reconfirm_customers", EN)).toBe("chase + reconfirm");
    expect(proposalLabel("ask_partial", EN)).toBe("ask partial");
    expect(proposalLabel("accept", EN)).toBe("accept");
    expect(proposalLabel("chase", EN)).toBe("chase");
  });

  it("labels audit values and passes unknown ones through", () => {
    expect(anyProposalLabel("chase_and_reconfirm_customers", EN)).toBe("chase + reconfirm");
    expect(anyProposalLabel("something_new", EN)).toBe("something_new");
    expect(anyPlannerActionLabel("reject", EN)).toBe("Reject");
    expect(anyPlannerActionLabel("toString", EN)).toBe("toString");
    expect(proposalLabel("chase_and_reconfirm_customers", IT)).toBe("sollecita + riconferma");
    expect(anyPlannerActionLabel("reject", IT)).toBe("Rifiuta");
  });

  it("urgency tones: High is late, Medium at risk, Low quiet", () => {
    expect(URGENCY_TONE).toEqual({ High: "late", Medium: "risk", Low: "idle" });
  });
});

describe("source badge", () => {
  it("announced has no estimate detail", () => {
    expect(sourceBadge({ source: "announced", p_late: null }, EN)).toEqual({ label: "Announced", detail: null });
  });

  it("predicted always says our estimate, with p_late when known", () => {
    expect(sourceBadge({ source: "predicted", p_late: 0.589 }, EN)).toEqual({ label: "Predicted", detail: "Late probability 59% · our estimate" });
    expect(sourceBadge({ source: "predicted", p_late: null }, EN)).toEqual({ label: "Predicted", detail: "our estimate" });
    expect(sourceBadge({ source: "predicted", p_late: 0.589 }, IT)).toEqual({ label: "Previsto", detail: "Probabilità di ritardo 59% · nostra stima" });
  });
});

describe("number formatting", () => {
  it.each([
    [0, "0 d"],
    [3, "+3 d"],
    [-2, "−2 d"],
    [1.5, "+1.5 d"],
  ])("formatSignedDays(%s) = %s", (days, text) => expect(formatSignedDays(days, "en")).toBe(text));

  it.each([
    [null, { text: "—", late: false }],
    [-1, { text: "late by 1 day", late: true }],
    [-3, { text: "late by 3 days", late: true }],
    [-2.5, { text: "late by 2.5 days", late: true }],
    [0, { text: "0 d margin", late: false }],
    [4, { text: "+4 d margin", late: false }],
  ])("slackText(%s)", (slack, expected) => expect(slackText(slack, EN)).toEqual(expected));

  it("margin text and percent", () => {
    expect(marginText(null, EN)).toBe("no customer late");
    expect(marginText(-1, EN)).toBe("−1 d");
    expect(formatPercent(0.505, "en")).toBe("51%");
    expect(marginText(null, IT)).toBe("nessun cliente in ritardo");
    expect(slackText(-2.5, IT)).toEqual({ text: "in ritardo di 2,5 giorni", late: true });
    expect(slackText(4, IT)).toEqual({ text: "margine +4 g", late: false });
  });

  it("display codes", () => {
    expect(poLineCode({ a: "2025", n: "1370", r: "1" })).toBe("O202500001370 /1");
    expect(poLineCode({ a: "2025", n: "X1", r: "2" })).toBe("O2025X1 /2");
    expect(customerCode("2025", "5361", "1")).toBe("R202500005361 /1");
    expect(customerCode("2025", "A7", null)).toBe("R2025A7 /");
    expect(customerCode(null, "5361", "1")).toBeNull();
  });
});

describe("filters", () => {
  it("defaults to all sources, announced mode, every urgency", () => {
    expect(parseTodayFilters({})).toEqual({ source: "all", mode: "announced", urgency: [], linkByHand: false, group: "all" });
  });

  it("reads valid values and drops the rest", () => {
    expect(parseTodayFilters({ source: "predicted", mode: "with_slip", urgency: ["Low", "High", "x"] })).toEqual({
      source: "predicted",
      mode: "with_slip",
      urgency: ["High", "Low"],
      linkByHand: false,
      group: "all",
    });
    expect(parseTodayFilters({ source: ["announced"], mode: "bogus", urgency: "Medium" })).toEqual({
      source: "announced",
      mode: "announced",
      urgency: ["Medium"],
      linkByHand: false,
      group: "all",
    });
    expect(parseTodayFilters({ source: "nope" }).source).toBe("all");
    expect(parseTodayFilters({ link: "hand" }).linkByHand).toBe(true);
    expect(parseTodayFilters({ link: "other" }).linkByHand).toBe(false);
  });

  it("filters by urgency and link by hand, keeping the ranking", () => {
    const items = [
      { k: 1, urgency: "High" as const, link_by_hand: false },
      { k: 2, urgency: "Low" as const, link_by_hand: true },
      { k: 3, urgency: "High" as const, link_by_hand: true },
    ];
    expect(filterToday(items, { urgency: [], linkByHand: false })).toEqual(items);
    expect(filterToday(items, { urgency: [], linkByHand: true })).toEqual([items[1], items[2]]);
    expect(filterToday(items, { urgency: ["High"], linkByHand: true })).toEqual([items[2]]);
  });

  it("counters toggle their filter in the URL", () => {
    const empty = new URLSearchParams("as_of=2025-06-16&line=x");
    const high = { param: "urgency", value: "High" } as const;
    const low = { param: "urgency", value: "Low" } as const;
    const announced = { param: "source", value: "announced" } as const;
    const hand = { param: "link", value: "hand" } as const;

    const withHigh = toggleCounter(empty, high);
    expect(withHigh.getAll("urgency")).toEqual(["High"]);
    expect(withHigh.get("as_of")).toBe("2025-06-16");
    expect(counterActive(withHigh, high)).toBe(true);
    expect(counterActive(withHigh, low)).toBe(false);
    expect(toggleCounter(withHigh, low).getAll("urgency")).toEqual(["High", "Low"]);
    expect(toggleCounter(withHigh, high).getAll("urgency")).toEqual([]);

    const onlyAnnounced = toggleCounter(empty, announced);
    expect(onlyAnnounced.get("source")).toBe("announced");
    expect(counterActive(onlyAnnounced, announced)).toBe(true);
    expect(toggleCounter(onlyAnnounced, announced).has("source")).toBe(false);
    expect(toggleCounter(onlyAnnounced, { param: "source", value: "predicted" }).get("source")).toBe("predicted");
    expect(counterActive(toggleCounter(empty, hand), hand)).toBe(true);
  });

  it.each([
    [{}, "all"],
    [{ group: "late" }, "late"],
    [{ group: "confirmed" }, "confirmed"],
    [{ group: "open_question" }, "open_question"],
    [{ group: ["confirmed", "late"] }, "confirmed"],
    [{ group: "all" }, "all"],
    [{ group: "Late" }, "all"],
    [{ group: "solicitation" }, "all"],
  ] as [Record<string, string | string[]>, string][])("reads the planner group %j as %s", (raw, expected) => {
    expect(parseTodayFilters(raw).group).toBe(expected);
  });

  const GROUPED = [
    { k: 1, urgency: "High" as const, link_by_hand: false, group: "late" as const },
    { k: 2, urgency: "Low" as const, link_by_hand: false, group: "confirmed" as const },
    { k: 3, urgency: "Medium" as const, link_by_hand: true, group: "open_question" as const },
    { k: 4, urgency: "High" as const, link_by_hand: true, group: "late" as const },
    { k: 5, urgency: "Low" as const, link_by_hand: false },
  ];

  it.each([
    ["all", [], false, [1, 2, 3, 4, 5]],
    ["late", [], false, [1, 4]],
    ["confirmed", [], false, [2]],
    ["open_question", [], false, [3]],
    ["late", [], true, [4]],
    ["late", ["Low"], false, []],
    ["confirmed", ["Low"], false, [2]],
    ["all", ["Low"], false, [2, 5]],
  ] as const)("group %s, urgency %j, link by hand %s keeps %j in the ranking", (group, urgency, linkByHand, keys) => {
    expect(filterToday(GROUPED, { group, urgency: [...urgency], linkByHand }).map((i) => i.k)).toEqual(keys);
  });

  it("without a group filter, filterToday behaves as before (default all)", () => {
    expect(filterToday(GROUPED, { urgency: [], linkByHand: false })).toEqual(GROUPED);
  });

  it.each([
    ["", { param: "group", value: "late" }, "group=late"],
    ["group=late", { param: "group", value: "late" }, ""],
    ["group=late", { param: "group", value: "confirmed" }, "group=confirmed"],
    ["group=confirmed&urgency=High", { param: "group", value: "open_question" }, "group=open_question&urgency=High"],
  ] as const)("group counter on %j toggles %j to %j", (query, counter, expected) => {
    const params = new URLSearchParams(query);
    const next = toggleCounter(params, counter);
    expect(next.toString()).toBe(expected);
    expect(counterActive(next, counter)).toBe(expected.includes(`group=${counter.value}`));
  });

  it("Clear filters removes the group with the other counter params", () => {
    expect(COUNTER_PARAMS).toEqual(["source", "group", "urgency", "link"]);
  });

  it.each([
    ["late", "Late", "In ritardo", "late"],
    ["confirmed", "Confirmed", "Confermato", "ok"],
    ["open_question", "Open question", "Domanda aperta", "wait"],
  ] as const)("labels the planner group %s in both languages", (group, en, itText, tone) => {
    expect(plannerGroupLabel(group, EN)).toBe(en);
    expect(plannerGroupLabel(group, IT)).toBe(itText);
    expect(GROUP_TONE[group]).toBe(tone);
  });

  it("urgency filter keeps the API ranking", () => {
    const items = [{ urgency: "Low" as const }, { urgency: "High" as const }, { urgency: "Medium" as const }, { urgency: "High" as const }];
    expect(filterByUrgency(items, [])).toEqual(items);
    expect(filterByUrgency(items, ["High", "Low"])).toEqual([items[0], items[1], items[3]]);
  });

  it("Today splits announced first, predicted second, each in the API ranking", () => {
    const items = [
      { k: 1, source: "predicted" as const },
      { k: 2, source: "announced" as const },
      { k: 3, source: "predicted" as const },
      { k: 4, source: "announced" as const },
    ];
    expect(splitBySource(items)).toEqual({ announced: [items[1], items[3]], predicted: [items[0], items[2]] });
    expect(splitBySource([])).toEqual({ announced: [], predicted: [] });
  });

  it("groups by urgency High, Medium, Low, keeps the ranking inside and drops empty groups", () => {
    const items = [
      { k: 1, urgency: "High" as const },
      { k: 2, urgency: "Low" as const },
      { k: 3, urgency: "High" as const },
    ];
    expect(groupByUrgency(items)).toEqual([
      { urgency: "High", items: [items[0], items[2]], total: 2 },
      { urgency: "Low", items: [items[1]], total: 1 },
    ]);
    expect(groupByUrgency([])).toEqual([]);
  });

  it("counts the whole section in the group total when only a preview is shown", () => {
    const all = [
      { k: 1, urgency: "High" as const },
      { k: 2, urgency: "High" as const },
      { k: 3, urgency: "Low" as const },
      { k: 4, urgency: "High" as const },
      { k: 5, urgency: "Medium" as const },
    ];
    const preview = all.slice(0, 2);
    expect(groupByUrgency(preview, all)).toEqual([{ urgency: "High", items: [all[0], all[1]], total: 3 }]);
    expect(groupHeader("Alta", 2, 3, IT)).toBe("Alta · 3 (2 mostrate)");
    expect(groupHeader("High", 2, 3, EN)).toBe("High · 3 (2 shown)");
    expect(groupHeader("Alta", 3, 3, IT)).toBe("Alta · 3");
  });

  it("labels the link confidence, the demand source and the agent's display text per language", () => {
    expect(confidenceLabel("high", IT)).toBe("alta");
    expect(confidenceLabel("low", EN)).toBe("low");
    expect(demandSourceLabel("as_built", IT)).toBe("da distinta montata");
    expect(demandSourceLabel("as_built", EN)).toBe("as built");
    expect(demandSourceLabel("bom", IT)).toBe("da distinta base");
    const text = { it: "1 riga cliente andrebbe in ritardo.", en: "1 customer line would ship late." };
    expect(localized(text, IT)).toBe(text.it);
    expect(localized(text, EN)).toBe(text.en);
  });

  it("event keys and links", () => {
    expect(isEventKey("announced-22")).toBe(true);
    expect(isEventKey("predicted-1000002")).toBe(true);
    expect(isEventKey("announced-")).toBe(false);
    expect(isEventKey("../etc")).toBe(false);
    expect(eventHref("announced-22", "announced")).toBe("/events/announced-22");
    expect(eventHref("announced-22", "with_slip")).toBe("/events/announced-22?mode=with_slip");
  });
});

describe("impact tree", () => {
  it("level-1 demands are roots; a higher level hangs under the order that makes its need item", () => {
    const links = [
      link({ prod_item: "FP1", pn: "1" }),
      link({ prod_item: "FP2", pn: "2" }),
      link({ level: 2, need_item: "FP2", prod_item: "TOP", pn: "3" }),
      link({ level: 3, need_item: "TOP", prod_item: "KIT", pn: "4" }),
    ];
    const tree = buildImpactTree(links);
    expect(tree.map((n) => n.link.pn)).toEqual(["1", "2"]);
    expect(tree[0].children).toEqual([]);
    expect(tree[1].children.map((n) => n.link.pn)).toEqual(["3"]);
    expect(tree[1].children[0].children.map((n) => n.link.pn)).toEqual(["4"]);
    expect(countNodes(tree)).toBe(4);
  });

  it("never drops a link without a parent", () => {
    const tree = buildImpactTree([link({ level: 2, need_item: "NOBODY", prod_item: "X" }), link({ prod_item: null })]);
    expect(tree).toHaveLength(2);
    expect(countNodes(buildImpactTree([]))).toBe(0);
  });

  it("does not hang a child under a parent with no production item", () => {
    const tree = buildImpactTree([link({ prod_item: null, need_item: null }), link({ level: 2, need_item: null })]);
    expect(tree).toHaveLength(2);
  });
});

describe("decision", () => {
  it("names a stale page (409) apart from a gone item (404) and a failed save", () => {
    expect(decisionFailure(409, EN)).toBe(EN("decision.changed"));
    expect(decisionFailure(409, IT)).toBe(IT("decision.changed"));
    expect(decisionFailure(409, EN)).not.toBe(decisionFailure(404, EN));
    expect(decisionFailure(404, EN)).toBe(EN("decision.gone"));
    for (const status of [0, 422, 500, 503]) expect(decisionFailure(status, EN)).toBe(EN("decision.saveFailed"));
  });

  it("accept may go without a reason; edit and reject need one", () => {
    expect(decisionError("accept", "", EN)).toBeNull();
    expect(decisionError("reject", "  ", EN)).toBe("A reason is required to reject");
    expect(decisionError("edit", "", EN)).toBe("A reason is required to edit");
    expect(decisionError("reject", "wrong line", EN)).toBeNull();
    expect(decisionError("accept", "x".repeat(REASON_MAX + 1), EN)).toMatch(/under 500/);
    expect(decisionError("reject", "", IT)).toBe("Serve un motivo per rifiutare");
  });
});

describe("schemas", () => {
  it("parse a card and a page", () => {
    expect(EventCard.parse(CARD).action).toBe("chase_and_reconfirm_customers");
    const page = EventsResponse.parse({
      as_of: "2025-06-16",
      mode: "announced",
      summary: {
        as_of: "2025-06-16",
        announced: 5,
        predicted: 40,
        link_by_hand: 0,
        by_urgency: { High: 26, Medium: 3, Low: 16 },
        by_proposal: { accept: 16 },
        risk_scoring_date: "2025-06-16",
        risk_selection: "top_k=50",
      },
      items: [CARD],
    });
    expect(page.items).toHaveLength(1);
    expect(() => EventCard.parse({ ...CARD, action: "send" })).toThrow();
  });

  it.each([
    ["absent (older agent)", {}, undefined],
    ["late", { group: "late" }, "late"],
    ["confirmed", { group: "confirmed" }, "confirmed"],
    ["open_question", { group: "open_question" }, "open_question"],
  ] as const)("a card's group: %s", (_name, over, expected) => {
    expect(EventCard.parse({ ...CARD, ...over }).group).toBe(expected);
  });

  it("refuses an unknown group", () => {
    expect(() => EventCard.parse({ ...CARD, group: "solicitation" })).toThrow();
  });

  it("reads by_group when the agent sends it, and parses without it", () => {
    const summary = {
      as_of: "2025-06-16",
      announced: 5,
      predicted: 40,
      link_by_hand: 0,
      by_urgency: { High: 26, Medium: 3, Low: 16 },
      by_proposal: { accept: 16 },
      risk_scoring_date: "2025-06-16",
      risk_selection: "top_k=50",
    };
    const base = { as_of: "2025-06-16", mode: "announced", items: [] };
    expect(EventsResponse.parse({ ...base, summary }).summary.by_group).toBeUndefined();
    const byGroup = { late: 41, confirmed: 3, open_question: 1 };
    expect(EventsResponse.parse({ ...base, summary: { ...summary, by_group: byGroup } }).summary.by_group).toEqual(byGroup);
  });
});

describe("lastCompleteDay", () => {
  it("offers the last complete day only on an empty day after it", () => {
    expect(lastCompleteDay(0, "2026-11-17", "2026-11-16")).toBe("2026-11-16");
    expect(lastCompleteDay(3, "2026-11-17", "2026-11-16")).toBeNull();
    expect(lastCompleteDay(0, "2026-11-16", "2026-11-16")).toBeNull();
    expect(lastCompleteDay(0, "2026-11-17", undefined)).toBeNull();
  });
});

