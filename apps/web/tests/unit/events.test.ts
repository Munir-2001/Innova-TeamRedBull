import { describe, expect, it } from "vitest";

import { EventCard, EventsResponse, ImpactLink, type ImpactLink as Link } from "@/lib/api/events";
import {
  anyPlannerActionLabel,
  anyProposalLabel,
  buildImpactTree,
  countNodes,
  customerCode,
  decisionError,
  eventHref,
  filterByUrgency,
  formatDays,
  formatPercent,
  isEventKey,
  marginText,
  parseTodayFilters,
  poLineCode,
  proposalLabel,
  REASON_MAX,
  slackText,
  sourceBadge,
  URGENCY_TONE,
} from "@/lib/events";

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
    expect(proposalLabel("chase_and_reconfirm_customers")).toBe("chase + reconfirm");
    expect(proposalLabel("ask_partial")).toBe("ask partial");
    expect(proposalLabel("accept")).toBe("accept");
    expect(proposalLabel("chase")).toBe("chase");
  });

  it("labels audit values and passes unknown ones through", () => {
    expect(anyProposalLabel("chase_and_reconfirm_customers")).toBe("chase + reconfirm");
    expect(anyProposalLabel("something_new")).toBe("something_new");
    expect(anyPlannerActionLabel("reject")).toBe("Reject");
    expect(anyPlannerActionLabel("toString")).toBe("toString");
  });

  it("urgency tones: High is late, Medium at risk, Low quiet", () => {
    expect(URGENCY_TONE).toEqual({ High: "late", Medium: "risk", Low: "idle" });
  });
});

describe("source badge", () => {
  it("announced has no estimate detail", () => {
    expect(sourceBadge({ source: "announced", p_late: null })).toEqual({ label: "Announced", detail: null });
  });

  it("predicted always says our estimate, with p_late when known", () => {
    expect(sourceBadge({ source: "predicted", p_late: 0.589 })).toEqual({ label: "Predicted", detail: "p_late 59% · our estimate" });
    expect(sourceBadge({ source: "predicted", p_late: null })).toEqual({ label: "Predicted", detail: "our estimate" });
  });
});

describe("number formatting", () => {
  it.each([
    [0, "0 d"],
    [3, "+3 d"],
    [-2, "−2 d"],
    [1.5, "+1.5 d"],
  ])("formatDays(%s) = %s", (days, text) => expect(formatDays(days)).toBe(text));

  it.each([
    [null, { text: "—", late: false }],
    [-1, { text: "late by 1 day", late: true }],
    [-3, { text: "late by 3 days", late: true }],
    [-2.5, { text: "late by 2.5 days", late: true }],
    [0, { text: "0 d margin", late: false }],
    [4, { text: "+4 d margin", late: false }],
  ])("slackText(%s)", (slack, expected) => expect(slackText(slack)).toEqual(expected));

  it("margin text and percent", () => {
    expect(marginText(null)).toBe("no customer late");
    expect(marginText(-1)).toBe("−1 d");
    expect(formatPercent(0.505)).toBe("51%");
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
    expect(parseTodayFilters({})).toEqual({ source: "all", mode: "announced", urgency: [] });
  });

  it("reads valid values and drops the rest", () => {
    expect(parseTodayFilters({ source: "predicted", mode: "with_slip", urgency: ["Low", "High", "x"] })).toEqual({
      source: "predicted",
      mode: "with_slip",
      urgency: ["High", "Low"],
    });
    expect(parseTodayFilters({ source: ["announced"], mode: "bogus", urgency: "Medium" })).toEqual({
      source: "announced",
      mode: "announced",
      urgency: ["Medium"],
    });
    expect(parseTodayFilters({ source: "nope" }).source).toBe("all");
  });

  it("urgency filter keeps the API ranking", () => {
    const items = [{ urgency: "Low" as const }, { urgency: "High" as const }, { urgency: "Medium" as const }, { urgency: "High" as const }];
    expect(filterByUrgency(items, [])).toEqual(items);
    expect(filterByUrgency(items, ["High", "Low"])).toEqual([items[0], items[1], items[3]]);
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
  it("accept may go without a reason; edit and reject need one", () => {
    expect(decisionError("accept", "")).toBeNull();
    expect(decisionError("reject", "  ")).toBe("A reason is required to reject");
    expect(decisionError("edit", "")).toBe("A reason is required to edit");
    expect(decisionError("reject", "wrong line")).toBeNull();
    expect(decisionError("accept", "x".repeat(REASON_MAX + 1))).toMatch(/under 500/);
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
});
