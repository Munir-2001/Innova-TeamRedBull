import { describe, expect, it } from "vitest";

import { formatRoute, isDay, isEventKey, parseRoute } from "./route";

describe("hash routes", () => {
  it.each([
    ["", { page: "today", asOf: undefined, mode: "announced" }],
    ["#/", { page: "today", asOf: undefined, mode: "announced" }],
    ["#/?as_of=2025-06-16", { page: "today", asOf: "2025-06-16", mode: "announced" }],
    ["#/orders?as_of=2025-06-16&mode=with_slip", { page: "orders", asOf: "2025-06-16", mode: "with_slip" }],
    ["#/events/announced-22?as_of=2025-06-16", { page: "event", key: "announced-22", asOf: "2025-06-16", mode: "announced" }],
    ["#/events/predicted-3", { page: "event", key: "predicted-3", asOf: undefined, mode: "announced" }],
    ["#/customers?as_of=2025-06-16", { page: "customers", asOf: "2025-06-16", mode: "announced" }],
    ["#/settings", { page: "settings", asOf: undefined, mode: "announced" }],
    ["#/confirmations?as_of=2025-06-16", { page: "confirmations", asOf: "2025-06-16", mode: "announced" }],
    ["#/suppliers?as_of=2025-06-16", { page: "suppliers", asOf: "2025-06-16", mode: "announced" }],
    ["#/suppliers/SUP-1?as_of=2025-06-16", { page: "suppliers", key: "SUP-1", asOf: "2025-06-16", mode: "announced" }],
    // unknown or unsafe input falls back to Today / drops the value
    ["#/events/../../login", { page: "today", asOf: undefined, mode: "announced" }],
    ["#/events/announced-22x", { page: "today", asOf: undefined, mode: "announced" }],
    ["#/suppliers/../x", { page: "today", asOf: undefined, mode: "announced" }],
    ["#/?as_of=2025-02-30&mode=fast", { page: "today", asOf: undefined, mode: "announced" }],
  ])("%s", (hash, expected) => {
    expect(parseRoute(hash)).toEqual(expected);
  });

  it.each(["#/", "#/?as_of=2025-06-16", "#/orders?as_of=2025-06-16&mode=with_slip", "#/events/announced-22?as_of=2025-06-16", "#/customers?as_of=2025-06-16", "#/settings", "#/suppliers/SUP-1?as_of=2025-06-16", "#/confirmations?as_of=2025-06-16"])(
    "%s survives a round trip (reload, back button)",
    (hash) => {
      expect(formatRoute(parseRoute(hash))).toBe(hash);
    },
  );

  it("validates keys and days", () => {
    expect(isEventKey("predicted-12")).toBe(true);
    expect(isEventKey("announced-")).toBe(false);
    expect(isDay("2025-12-31")).toBe(true);
    expect(isDay("2025-13-01")).toBe(false);
    expect(isDay(null)).toBe(false);
  });
});
