import { describe, expect, it } from "vitest";

import { SimClock, SimInfo } from "@/lib/api/sim";
import { makeT } from "@/lib/i18n/translate";
import { canAccess } from "@/lib/roles";
import {
  canMoveClock,
  chartData,
  clockFailure,
  dayNumber,
  daysTotal,
  isSimDay,
  shellSim,
  shiftDay,
  shortSimId,
  simBandText,
  simRows,
  statusLabel,
  stepView,
  timePassDay,
  totals,
} from "@/lib/sim";

const en = makeT("en");
const SIM = { simId: "7f3a2b9c00112233", start: "2025-06-14", end: "2025-06-20", clockDay: "2025-06-17", canMove: true };

const day = (d: string, events: number, high = 0) => ({
  day: d,
  emails: events + 1,
  events,
  announced: events,
  predicted: 0,
  high,
  medium: events - high,
  low: 0,
  link_by_hand: 1,
});

describe("sim clock roles", () => {
  it.each([
    ["admin", true],
    ["mrp_controller", true],
    ["controller", true], // legacy name of the same stored role
    ["buyer", false],
    ["planner", false],
    ["sales", false],
  ] as const)("%s moves the clock: %s", (role, expected) => {
    expect(canMoveClock(role)).toBe(expected);
    expect(canAccess("/simulation", role)).toBe(expected);
  });

  it("builds the shell's simulation from the agent clock and the role", () => {
    const clock = { enabled: true as const, sim_id: "abcdef0123456789", start: "2025-01-01", end: "2025-12-31", day: "2025-06-17" };
    expect(shellSim(clock, "buyer")).toEqual({ simId: "abcdef0123456789", start: "2025-01-01", end: "2025-12-31", clockDay: "2025-06-17", canMove: false });
    expect(shellSim(clock, "admin").canMove).toBe(true);
  });
});

describe("stepper", () => {
  it.each([
    ["2025-06-17", -1, "2025-06-16"],
    ["2025-06-16", 1, "2025-06-17"],
    ["2025-06-17", 1, null], // never past the simulated day
    ["2025-06-14", -1, null], // never before the first day
  ] as const)("stepView(%s, %s) = %s", (asOf, dir, expected) => {
    expect(stepView(asOf, dir, SIM)).toBe(expected);
  });

  it("passes time one calendar day, across a weekend and a month, and stops on the last day", () => {
    expect(timePassDay(SIM)).toBe("2025-06-18");
    expect(timePassDay({ end: "2025-07-31", clockDay: "2025-06-30" })).toBe("2025-07-01");
    expect(timePassDay({ end: "2025-06-30", clockDay: "2025-06-28" })).toBe("2025-06-29"); // Saturday -> Sunday
    expect(timePassDay({ ...SIM, clockDay: SIM.end })).toBeNull();
  });

  it.each([
    ["2025-06-14", true],
    ["2025-06-20", true],
    ["2025-06-13", false],
    ["2025-06-21", false],
    ["2025-02-30", false],
    ["17/06/2025", false],
    ["", false],
  ])("isSimDay(%s) = %s", (d, expected) => {
    expect(isSimDay(d, SIM)).toBe(expected);
  });

  it("numbers the days 1-based", () => {
    expect(dayNumber("2025-06-14", SIM.start)).toBe(1);
    expect(dayNumber(SIM.clockDay, SIM.start)).toBe(4);
    expect(daysTotal(SIM.start, SIM.end)).toBe(7);
    expect(daysTotal("2025-01-01", "2025-12-31")).toBe(365);
    expect(shiftDay("2025-03-30", 1)).toBe("2025-03-31"); // DST change in Italy: still one day
  });
});

describe("band", () => {
  it("names the simulated day, the run, our estimates and that no email is sent", () => {
    expect(simBandText(SIM, SIM.clockDay, en)).toBe("Simulated day: 17/06/2025 · run 7f3a2b · our estimates · no email is sent");
    expect(simBandText(SIM, "2025-06-15", en)).toBe(
      "Simulated day: 17/06/2025 · viewing 15/06/2025 · run 7f3a2b · our estimates · no email is sent",
    );
    expect(simBandText(SIM, SIM.clockDay, makeT("it"))).toBe(
      "Giorno simulato: 17/06/2025 · run 7f3a2b · nostre stime · nessuna email viene inviata",
    );
    expect(shortSimId("abc")).toBe("abc");
  });

  it.each([
    [403, "Only admin and MRP controllers move the simulated day."],
    [422, "That day is outside the simulation or after the data export."],
    [503, "The simulated day could not be changed. Try again."],
  ])("clock failure %s", (status, text) => {
    expect(clockFailure(status, en)).toBe(text);
  });

  it("labels the run status", () => {
    expect(statusLabel("done", en)).toBe("done");
    expect(statusLabel("running", makeT("it"))).toBe("in corso");
    expect(statusLabel("budget_reached", en)).toBe("budget_reached");
  });
});

describe("simulation page helpers", () => {
  const days = [day("2025-06-18", 2), day("2025-06-16", 5, 2), day("2025-06-17", 0)];

  it("sorts the rows by day and marks the clock day and the days after it", () => {
    const rows = simRows(days, "2025-06-17");
    expect(rows.map((r) => [r.day, r.isClock, r.afterClock])).toEqual([
      ["2025-06-16", false, false],
      ["2025-06-17", true, false],
      ["2025-06-18", false, true],
    ]);
  });

  it("charts events by urgency per day, and sums the counts", () => {
    expect(chartData(days)).toEqual([
      { day: "2025-06-16", high: 2, medium: 3, low: 0 },
      { day: "2025-06-17", high: 0, medium: 0, low: 0 },
      { day: "2025-06-18", high: 0, medium: 2, low: 0 },
    ]);
    expect(totals(days)).toEqual({ emails: 10, events: 7, high: 2, linkByHand: 3 });
    expect(totals([])).toEqual({ emails: 0, events: 0, high: 0, linkByHand: 0 });
  });
});

describe("schemas", () => {
  it("parses the disabled answers as they are", () => {
    expect(SimInfo.parse({ enabled: false })).toEqual({ enabled: false });
    expect(SimClock.parse({ enabled: false })).toEqual({ enabled: false });
  });

  it("parses an enabled clock without a row yet", () => {
    const clock = SimClock.parse({ enabled: true, sim_id: "0123456789abcdef", start: "2025-01-01", end: "2025-01-31", day: "2025-01-01" });
    expect(clock.enabled && clock.entry_id).toBeUndefined();
  });
});
