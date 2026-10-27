import { describe, expect, it } from "vitest";

import { formatDay, formatGreetingDate, formatLongDay, formatShortDay, relativeTo, relativeWd, signedWd } from "@/lib/dates";
import { isWorkingDay, italianHolidays, parseDate, workingDaysBetween } from "@/lib/workdays";

describe("Italian working days (mirrors agent workdays.py)", () => {
  it.each([
    ["2025-10-24", true],
    ["2025-10-25", false],
    ["2025-12-25", false],
    ["2025-08-15", false],
    ["2025-04-21", false], // Easter Monday 2025
    ["2024-04-01", false], // Easter Monday 2024
    ["2025-06-02", false],
  ])("%s working = %s", (iso, expected) => {
    expect(isWorkingDay(parseDate(iso))).toBe(expected);
  });

  it("has 11 national holidays per year", () => {
    expect(italianHolidays(2025).size).toBe(11);
  });

  it.each([
    ["2025-10-24", "2025-10-27", 1],
    ["2025-10-27", "2025-10-24", -1],
    ["2025-12-23", "2025-12-29", 2],
    ["2025-06-30", "2025-06-30", 0],
  ])("working days %s -> %s = %i", (a, b, n) => {
    expect(workingDaysBetween(a, b)).toBe(n);
  });
});

describe("date formatting", () => {
  it("formats short and long days", () => {
    expect(formatDay("2025-03-12")).toBe("12 Mar");
    expect(formatDay("2024-03-12", "2025-06-30")).toBe("12 Mar 2024");
    expect(formatLongDay("2025-06-30")).toBe("30 Jun 2025");
    expect(formatShortDay("2025-06-30")).toBe("Mon 30.06.2025");
    expect(formatShortDay("2025-01-05")).toBe("Sun 05.01.2025");
    expect(formatGreetingDate("2025-06-30")).toEqual({ weekday: "Monday", date: "30 June" });
  });

  it("formats relative working days", () => {
    expect(relativeWd(0)).toBe("today");
    expect(relativeWd(3)).toBe("in 3 wd");
    expect(relativeWd(-2)).toBe("2 wd ago");
    expect(relativeTo("2025-07-03", "2025-06-30")).toEqual({ wd: 3, label: "in 3 wd" });
    expect(signedWd(4)).toBe("+4 wd");
    expect(signedWd(-2)).toBe("−2 wd");
    expect(signedWd(0)).toBe("0 wd");
  });
});
