import { describe, expect, it } from "vitest";

import { EventDetail, LinksResponse } from "@/lib/api/events";

/** A minimal event detail as the agent sends it (invented values). */
const DETAIL = {
  key: "announced-1",
  source: "announced",
  event_id: 1,
  event_key: "k1",
  as_of: "2025-06-16",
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
  arrival: { mode: "announced", d_original: "2025-06-20", arrivals: [{ on: "2025-07-04", qty: 10 }], delay_days: 14, shift_days: 3, estimated: true },
  impact: {
    summary: { demands: 1, demands_hit: 1, prod_orders_hit: 1, customer_lines_hit: 0, customers_hit: 0, short_qty: 4, worst_slack: null, max_delay_days: 5 },
  },
  proposal: { action: "chase", urgency: "Medium", reason: "r", partial_qty: null, partial_by: null, priority: 1.5, trace: ["t"] },
  text: { reason: { it: "r", en: "r" }, trace: [{ it: "t", en: "t" }], top_reasons: null },
  draft: null,
};

describe("the stock reading passes the web schema (the SPA's route handlers must not strip it)", () => {
  it("keeps the supply and summary stock fields", () => {
    const stock = { stock: 6, stock_known: true, stock_on_hand: 8, stock_overdue_qty: 2, stock_day: "2025-06-16", stock_note: "ok" };
    const parsed = EventDetail.parse({
      ...DETAIL,
      supply: { ...stock, item: "ITEM-1", supply: [] },
      impact: { summary: { ...DETAIL.impact.summary, stock_qty: 6, stock_on_hand: 8, stock_overdue_qty: 2, stock_day: "2025-06-16", stock_note: "ok" } },
    });
    expect(parsed.supply).toEqual(stock);
    expect(parsed.impact.summary).toMatchObject({ stock_qty: 6, stock_on_hand: 8, stock_overdue_qty: 2, stock_day: "2025-06-16", stock_note: "ok" });
  });

  it.each([
    ["unknown", { stock: null, stock_known: false, stock_note: "unknown_stale" }, "unknown_stale"],
    ["negative", { stock: 0, stock_known: true, stock_on_hand: -3, stock_day: "2025-06-16", stock_note: "negative" }, "negative"],
    ["STOCK_MODE=off", { stock: null, stock_known: false }, null],
  ])("%s: the note is kept as sent", (_name, supply, note) => {
    expect(EventDetail.parse({ ...DETAIL, supply }).supply?.stock_note ?? null).toBe(note);
  });

  it("an older agent without the fields still parses: no stock line, not a zero", () => {
    const parsed = EventDetail.parse(DETAIL);
    expect(parsed.supply).toBeUndefined();
    expect(parsed.impact.summary.stock_note).toBeNull();
    expect(parsed.impact.summary.stock_qty).toBeNull();
  });

  it("the links response keeps the total before paging", () => {
    const base = { as_of: "2025-06-16", mode: "announced", key: "announced-1", event_id: 1, items: [] };
    expect(LinksResponse.parse({ ...base, total: 12 }).total).toBe(12);
    expect(LinksResponse.parse(base).total).toBe(0);
  });
});
