import { describe, expect, it } from "vitest";

import { DAY, makeCard, makeDecided, makeDetail, makeEvents, makeLink, makeSupplierRow } from "../test/fixtures";
import { analysisFrom, caseFromDetail, casesFrom, customerRows, priorityOf, productionRows, riskFrom, statusOf, supplierFrom } from "./adapt";
import type { EventCard } from "./engine";

describe("statusOf: her tabs from the decision log, nothing else", () => {
  it.each([
    [null, "chase", "todo"],
    [null, "accept", "todo"],
    ["accept", "chase", "waiting"],
    ["accept", "ask_partial", "waiting"],
    ["accept", "chase_and_reconfirm_customers", "waiting"],
    ["edit", "chase", "waiting"],
    ["accept", "accept", "resolved"],
    ["edit", "accept", "resolved"],
    ["reject", "chase", "resolved"],
    ["reject", "accept", "resolved"],
  ] as const)("decision %s on proposal %s -> %s", (decision, proposal, status) => {
    expect(statusOf(decision, proposal)).toBe(status);
  });
});

describe("casesFrom: the engine's items become her cases", () => {
  it("keeps the engine's order, urgency and marks; the latest decision sets the tab", () => {
    const events = makeEvents([
      makeCard(1, { urgency: "High" }),
      makeCard(2, { urgency: "Medium", source: "predicted", estimated: true, link_by_hand: true }),
      makeCard(3, { urgency: "Low", action: "accept" }),
    ]);
    events.item_descriptions = { "ITEM-1": "Test description" };
    const cases = casesFrom(events, makeDecided(["announced-2", "accept"], ["announced-3", "accept"], ["announced-9", "reject"]));
    expect(cases.map((c) => c.id)).toEqual(["announced-1", "announced-2", "announced-3"]);
    expect(cases.map((c) => c.priority)).toEqual(["high", "medium", "low"]);
    expect(cases.map((c) => c.status)).toEqual(["todo", "waiting", "resolved"]);
    expect(cases[0].title).toEqual({ en: "reason 1", it: "motivo 1" });
    expect(cases[0].action).toEqual({ en: "Chase and reconfirm customers", it: "Sollecita e riconferma i clienti" });
    expect(cases[0].live).toMatchObject({ order_code: "PO-TEST-1", description: "Test description", decision: null, customer_lines_hit: 2, prod_orders_hit: 3 });
    expect(cases[1].live).toMatchObject({ source: "predicted", estimated: true, link_by_hand: true, decision: "accept" });
    // nothing invented: no email thread, no contact, no scripted next email
    expect(cases.every((c) => c.emails.length === 0 && c.contact === undefined && !c.has_next_email)).toBe(true);
  });

  it("an unknown action in the log is no decision", () => {
    const [only] = casesFrom(makeEvents([makeCard(1)]), makeDecided(["announced-1", "draft_copied"]));
    expect(only.status).toBe("todo");
    expect(only.live?.decision).toBeNull();
  });

  it("a card without a reason line is titled by its proposal", () => {
    const [only] = casesFrom(makeEvents([makeCard(1, { reason_line: null, action: "chase" })]), makeDecided());
    expect(only.title).toEqual({ en: "Chase", it: "Sollecita" });
  });

  it("keeps the PO line's recorded promise (a case from a confirmation), none from an older agent", () => {
    const promise = { doc_id: "e-1:0", sent_date: "2025-06-10", confirmed_date: "2025-07-01", confirmed_qty: 5, source: "planner" as const, late: true, case: true };
    const [withPromise] = casesFrom(makeEvents([makeCard(1, { promise, from_confirmation: true })]), makeDecided());
    expect(withPromise.live?.promise).toEqual(promise);
    const [without] = casesFrom(makeEvents([makeCard(1)]), makeDecided());
    expect(without.live?.promise).toBeNull();
  });
});

describe("the impact chain from the engine's links (renamed and grouped, never re-derived)", () => {
  it("one row per customer line, the tightest margin of its links, late lines first", () => {
    const rows = customerRows([
      makeLink(1, { cn: "C1", customer_slack: 2, hit: true, new_completion: "2025-07-01" }),
      makeLink(2, { cn: "C1", customer_slack: -3, hit: true, new_completion: "2025-07-05" }),
      makeLink(3, { cn: "C2", customer_slack: 5, hit: false }),
      makeLink(4, { cn: null }),
    ]);
    expect(rows.map((r) => [r.order, r.status, r.slack, r.expected])).toEqual([
      ["2025/C1/1", "late", -3, "2025-07-05"],
      ["2025/C2/1", "ok", 5, "2025-07-05"],
    ]);
  });

  it("a negative margin without a hit is not late (the engine's one rule)", () => {
    expect(customerRows([makeLink(1, { hit: false, customer_slack: -2 })])[0].status).toBe("ok");
  });

  it("one production order per code, with its own customer lines", () => {
    const prods = productionRows(
      [
        makeLink(1, { prod_code: "P1", cn: "C1", delay_days: 4 }),
        makeLink(2, { prod_code: "P1", cn: "C2", delay_days: 9 }),
        makeLink(3, { prod_code: "P2", cn: "C3", hit: false, customer_slack: 3 }),
        makeLink(4, { prod_code: null }),
      ],
      { "FG-1": "Finished good" },
    );
    expect(prods.map((p) => [p.order, p.status, p.customers?.length])).toEqual([
      ["P1", "late", 2],
      ["P2", "ok", 1],
    ]);
    expect(prods[0].note).toEqual({ en: "+9 days (our estimate)", it: "+9 giorni (nostra stima)" });
    expect(prods[0].description).toBe("Finished good");
    expect(prods[0]).toMatchObject({ planned_end: "2025-06-26", new_completion: "2025-07-05" });
    // what the engine has no data for stays out: no start, work centre or quantity
    expect(prods[0].start).toBeUndefined();
    expect(prods[0].workcenter).toBeUndefined();
    expect(prods[0].qty).toBeUndefined();
  });

  it("the PO line, no stock rows (the API's line is shown as given), the engine's reason", () => {
    const analysis = analysisFrom(makeDetail(), [makeLink(1)]);
    expect(analysis.components).toEqual([
      { po_line: "2025 / A / 1 / 1", erp_doc: "1/1", item: "ITEM-1", description: "", qty: 10, uom: "", agreed_date: "2025-06-20", new_date: "2025-07-01" },
    ]);
    expect(analysis.stock).toEqual([]);
    expect(analysis.buffer).toBeUndefined();
    expect(analysis.urgency_reason).toEqual({ en: "1 customer line would ship late.", it: "Una riga cliente andrebbe in ritardo." });
  });

  it("the opened case: a page of the links, the supplier's record, the open customer lines", () => {
    const [base] = casesFrom(makeEvents([makeCard(1)]), makeDecided());
    const links = { key: "announced-1", items: [makeLink(1), makeLink(2), makeLink(3)], total: 3 };
    const opened = caseFromDetail(base, makeDetail(), links, 2);
    expect(opened.analysis.production).toHaveLength(2);
    expect(opened.open_risks).toEqual(["2025/C1/1", "2025/C2/1"]);
    expect(opened.reliability).toMatchObject({ on_time_pct: 75, lines: 40, p80_reslip_days: 6 });
    expect(opened.recommendation?.action.en).toBe("Chase and reconfirm customers");
    expect(opened.live?.detail?.key).toBe("announced-1");
  });
});

describe("Orders at risk and Supplier analysis", () => {
  it("every item of the day is an at-risk line with its source; no money value", () => {
    const events = makeEvents([makeCard(1), makeCard(2, { source: "predicted", p_late: 0.7, urgency: "Low" })]);
    const risk = riskFrom(events);
    expect(risk.as_of).toBe(DAY);
    expect(risk.orders.map((o) => [o.id, o.source, o.urgency, o.link])).toEqual([
      ["announced-1", "email", "high", "announced-1"],
      ["announced-2", "model", "low", "announced-2"],
    ]);
    expect(risk.orders[1].live).toMatchObject({ p_late: 0.7, customer_lines_hit: 2, prod_orders_hit: 3 });
    expect(risk.orders.every((o) => o.value_at_risk_eur === undefined)).toBe(true);
    expect(risk.orders[0]).toMatchObject({ required: "2025-06-20", expected: "2025-07-04", slip_days: 14 });
  });

  it("a supplier row: percentages from shares, null stays null (never 0)", () => {
    const s = supplierFrom(makeSupplierRow(1, { score: null, on_time_share: null, mean_days_late: null, trend: null }));
    expect(s).toMatchObject({ id: "SUP-1", name: "SUP-1", initials: "-1", score: null, on_time_pct: null, avg_delay_days: null, trend: null });
    const scored = supplierFrom(makeSupplierRow(2, { on_time_share: 0.876, mean_days_late: 2.345 }));
    expect(scored).toMatchObject({ score: 88, on_time_pct: 88, avg_delay_days: 2.3, open_po_lines: 12, lines_at_risk: 2, delay_emails_90d: 2 });
    expect(scored.products).toEqual([{ code: "ITEM-2", name: "", deliveries: 10, otd_pct: 80 }]);
    // her fields without data are absent, not made up
    expect(scored.history).toBeUndefined();
    expect(scored.confirmation_accuracy_pct).toBeUndefined();
    expect(scored.response_hours).toBeUndefined();
  });

  it.each([
    ["High", "high"],
    ["Medium", "medium"],
    ["Low", "low"],
  ] as [EventCard["urgency"], string][])("urgency %s -> %s", (u, p) => {
    expect(priorityOf(u)).toBe(p);
  });
});
