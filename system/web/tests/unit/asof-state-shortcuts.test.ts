import { describe, expect, it } from "vitest";

import { isReplay, resolveAsOf, todayInRome, withAsOf } from "@/lib/asof";
import { parseLineFilters, parseLineKey, supplierOptions } from "@/lib/filters";
import { isTypingTarget, matchShortcut, shortcutsBlocked } from "@/lib/shortcuts";
import { makeT } from "@/lib/i18n/translate";
import { gapTone, riskTone, STATE_META, stateLabel } from "@/lib/state";
import { STATES } from "@/lib/api/schemas";

const TODAY = "2026-10-26";
const none = { meta: false, ctrl: false, alt: false };

describe("as_of", () => {
  it("validates and falls back to today", () => {
    expect(resolveAsOf("2025-06-30", TODAY)).toBe("2025-06-30");
    expect(resolveAsOf(["2025-06-30", "x"], TODAY)).toBe("2025-06-30");
    expect(resolveAsOf("2027-01-01", TODAY)).toBe(TODAY);
    expect(resolveAsOf("2025-02-30", TODAY)).toBe(TODAY);
    expect(resolveAsOf("30/06/2025", TODAY)).toBe(TODAY);
    expect(resolveAsOf(undefined, TODAY)).toBe(TODAY);
  });

  it("adds the param only in replay", () => {
    expect(withAsOf("/orders", "2025-06-30", TODAY)).toBe("/orders?as_of=2025-06-30");
    expect(withAsOf("/orders?scope=open", "2025-06-30", TODAY)).toBe("/orders?scope=open&as_of=2025-06-30");
    expect(withAsOf("/orders?as_of=2025-06-30", TODAY, TODAY)).toBe("/orders");
    expect(isReplay("2025-06-30", TODAY)).toBe(true);
  });

  it("computes today in Rome", () => {
    expect(todayInRome(new Date("2025-06-30T23:30:00Z"))).toBe("2025-07-01");
  });
});

describe("states and tones", () => {
  it("labels every state", () => {
    expect(STATES.every((s) => stateLabel(s, makeT("en")).length > 0 && stateLabel(s, makeT("it")).length > 0)).toBe(true);
    expect(stateLabel("at_risk", makeT("it"))).toBe("A rischio");
    expect(Object.keys(STATE_META)).toHaveLength(STATES.length);
  });
  it.each([
    [null, "idle"],
    [-2, "ok"],
    [0, "ok"],
    [2, "risk"],
    [9, "late"],
  ] as const)("gap %s -> %s", (gap, tone) => expect(gapTone(gap)).toBe(tone));
  it.each([
    [null, "idle"],
    [20, "ok"],
    [55, "risk"],
    [80, "late"],
  ] as const)("risk %s -> %s", (score, tone) => expect(riskTone(score)).toBe(tone));
});

describe("shortcuts", () => {
  it("handles g-sequences, / and cmd-k", () => {
    expect(matchShortcut("g", none, false)).toEqual({ action: null, pendingG: true });
    expect(matchShortcut("r", none, true).action).toEqual({ type: "go", href: "/orders" });
    expect(matchShortcut("t", none, true).action).toEqual({ type: "go", href: "/" });
    expect(matchShortcut("c", none, true).action).toEqual({ type: "go", href: "/customers" });
    expect(matchShortcut("f", none, true).action).toBeNull(); // the v1 follow-ups screen is gone
    expect(matchShortcut("x", none, true).action).toBeNull();
    expect(matchShortcut("/", none, false).action).toEqual({ type: "palette" });
    expect(matchShortcut("k", { ...none, meta: true }, false).action).toEqual({ type: "palette" });
    expect(matchShortcut("r", { ...none, ctrl: true }, true).action).toBeNull();
    expect(matchShortcut("r", none, false).action).toBeNull();
  });
  it("blocks single-key shortcuts in inputs, overlays and on repeat", () => {
    const body = document.body;
    const ev = (target: EventTarget, extra: Partial<KeyboardEvent> = {}) =>
      ({ target, repeat: false, defaultPrevented: false, ...extra }) as KeyboardEvent;
    expect(shortcutsBlocked(ev(body))).toBe(false);
    expect(shortcutsBlocked(ev(body, { repeat: true }))).toBe(true);
    expect(shortcutsBlocked(ev(body, { defaultPrevented: true }))).toBe(true);
    expect(shortcutsBlocked(ev(document.createElement("textarea")))).toBe(true);
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    const button = document.createElement("button");
    dialog.append(button);
    body.append(dialog);
    expect(shortcutsBlocked(ev(button))).toBe(true);
    expect(shortcutsBlocked(ev(body))).toBe(true); // an overlay is open anywhere
    dialog.remove();
    expect(shortcutsBlocked(ev(body))).toBe(false);
  });

  it("ignores typing targets", () => {
    expect(isTypingTarget(document.createElement("input"))).toBe(true);
    expect(isTypingTarget(document.createElement("div"))).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("URL filters", () => {
  it("whitelists values", () => {
    expect(
      parseLineFilters({ scope: "open", horizon: "20", state: ["overdue", "hack"], supplier: ["19010017", "x"], group: "1902", risk: "60", q: " VLV " }),
    ).toEqual({ scope: "open", horizon_wd: 20, state: ["overdue"], supplier: ["19010017"], group: "1902", risk_min: 60, q: "VLV" });
    expect(parseLineFilters({ scope: "evil", horizon: "7", group: "x", risk: "1" })).toEqual({
      scope: "at_risk",
      horizon_wd: 10,
      state: [],
      supplier: [],
      group: undefined,
      risk_min: undefined,
      q: undefined,
    });
    expect(parseLineKey({ line: "2025-OF-00398-10" })).toBe("2025-OF-00398-10");
    expect(parseLineKey({ line: "../x" })).toBeNull();
    expect(parseLineKey({})).toBeNull();
  });
});

describe("supplier filter options", () => {
  const line = (account: string, name: string | null, group: string) => ({ supplier: { account, name, group } });

  it("lists each supplier once, by name, with its groups", () => {
    const { suppliers, groups } = supplierOptions([
      line("19020045", "Beta", "1902"),
      line("19010017", "Alfa", "1901"),
      line("19020045", "Beta", "1902"),
      line("19030001", null, "1903"),
    ]);
    expect(suppliers).toEqual([
      { value: "19030001", label: "19030001" },
      { value: "19010017", label: "Alfa" },
      { value: "19020045", label: "Beta" },
    ]);
    expect(groups).toEqual(["1901", "1902", "1903"]);
  });

  it("keeps a selected supplier that has no line on screen", () => {
    const { suppliers, groups } = supplierOptions([], ["19010017"]);
    expect(suppliers).toEqual([{ value: "19010017", label: "19010017" }]);
    expect(groups).toEqual([]);
  });
});

describe("planner filter", () => {
  it("accepts a numeric planner id and drops anything else", () => {
    expect(parseLineFilters({ planner: "12" }).planner).toBe(12);
    expect(parseLineFilters({ planner: "12; drop" }).planner).toBeUndefined();
    expect(parseLineFilters({}).planner).toBeUndefined();
  });
});
