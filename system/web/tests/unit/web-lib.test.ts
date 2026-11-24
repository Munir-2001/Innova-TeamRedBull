import { describe, expect, it } from "vitest";

import { isRealDate, todayInRome } from "@/lib/asof";
import { decisionError, isEventKey } from "@/lib/events";
import { makeT } from "@/lib/i18n/translate";
import { canMoveClock, isSimDay } from "@/lib/sim";

const t = makeT("en");

describe("dates", () => {
  it.each([
    ["2025-06-16", true],
    ["2025-02-30", false],
    ["2025-6-16", false],
    ["", false],
  ])("%s real: %s", (value, want) => {
    expect(isRealDate(value)).toBe(want);
  });

  it("today in Rome crosses midnight in Italy, not in UTC", () => {
    expect(todayInRome(new Date("2025-06-15T22:30:00Z"))).toBe("2025-06-16");
  });
});

describe("event keys and decisions", () => {
  it.each([
    ["announced-22", true],
    ["predicted-1", true],
    ["announced-", false],
    ["other-1", false],
    ["announced-1234567890123", false],
  ])("%s valid: %s", (key, want) => {
    expect(isEventKey(key)).toBe(want);
  });

  it.each([
    ["accept", "", null],
    ["edit", " ", "A reason is required to edit"],
    ["reject", "", "A reason is required to reject"],
    ["reject", "x".repeat(501), "Keep the reason under 500 characters"],
    ["edit", "split in two", null],
  ] as const)("%s with %j -> %s", (action, reason, want) => {
    expect(decisionError(action, reason, t)).toBe(want);
  });
});

describe("simulation clock", () => {
  it.each([
    ["admin", true],
    ["mrp_controller", true],
    ["controller", true],
    ["buyer", false],
    ["planner", false],
    ["sales", false],
  ] as const)("%s may move it: %s", (role, want) => {
    expect(canMoveClock(role)).toBe(want);
  });

  it.each([
    ["2025-06-10", true],
    ["2025-06-01", true],
    ["2025-06-30", true],
    ["2025-05-31", false],
    ["2025-07-01", false],
    ["2025-06-31", false],
  ])("%s inside the range: %s", (day, want) => {
    expect(isSimDay(day, { start: "2025-06-01", end: "2025-06-30" })).toBe(want);
  });
});
