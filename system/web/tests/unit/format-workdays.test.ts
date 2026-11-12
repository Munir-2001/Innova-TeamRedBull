import { describe, expect, it } from "vitest";

import {
  formatDate,
  formatDateTime,
  formatDayCount,
  formatEuro,
  formatFixed,
  formatGreetingDate,
  formatNumber,
  formatPercent,
  formatShortDay,
  formatSignedDays,
  formatTime,
  formatWeekday,
  relativeTo,
  relativeWd,
  signedWd,
} from "@/lib/format";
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

describe("date formatting: dd/mm/yyyy in both languages", () => {
  it("formats business dates the same in IT and EN", () => {
    expect(formatDate("2025-03-12")).toBe("12/03/2025");
    expect(formatDate("2025-06-30T10:00:00Z")).toBe("30/06/2025");
  });

  it.each([
    ["it", "lun 30/06/2025", "lunedì", { weekday: "Lunedì", date: "30/06/2025" }],
    ["en", "Mon 30/06/2025", "Monday", { weekday: "Monday", date: "30/06/2025" }],
  ] as const)("weekdays in %s", (locale, short, weekday, greeting) => {
    expect(formatShortDay("2025-06-30", locale)).toBe(short);
    expect(formatWeekday("2025-06-30", locale)).toBe(weekday);
    expect(formatGreetingDate("2025-06-30", locale)).toEqual(greeting);
  });

  it("shows timestamps in Italian time", () => {
    expect(formatTime("2025-06-30T12:05:00Z", "it")).toBe("14:05");
    expect(formatTime("2025-06-30T12:05:00Z", "en")).toBe("14:05");
    expect(formatDateTime("2025-06-30T22:30:00Z", "it")).toBe("01/07/2025 00:30");
  });

  it("formats relative working days", () => {
    expect(relativeWd(0, "en")).toBe("today");
    expect(relativeWd(3, "en")).toBe("in 3 wd");
    expect(relativeWd(-2, "en")).toBe("2 wd ago");
    expect(relativeWd(3, "it")).toBe("tra 3 gg lav.");
    expect(relativeWd(-2, "it")).toBe("2 gg lav. fa");
    expect(relativeTo("2025-07-03", "2025-06-30", "en")).toEqual({ wd: 3, label: "in 3 wd" });
    expect(signedWd(4, "en")).toBe("+4 wd");
    expect(signedWd(-2, "en")).toBe("−2 wd");
    expect(signedWd(0, "it")).toBe("0 gg lav.");
  });
});

describe("number formatting: Italian separators in IT, English in EN", () => {
  it.each([
    ["it", 1234.5, "1.234,5"],
    ["en", 1234.5, "1,234.5"],
    ["it", 1234, "1.234"],
    ["en", 12, "12"],
    ["it", 1234567.891, "1.234.567,89"],
  ] as const)("%s %d -> %s", (locale, value, text) => {
    expect(formatNumber(value, locale)).toBe(text);
  });

  it.each([
    ["it", 1234.5, "1.234,50 €"],
    ["en", 1234.5, "1,234.50 €"],
    ["it", 0, "0,00 €"],
    ["it", 1239000, "1.239.000,00 €"],
    ["it", -200, "-200,00 €"],
  ] as const)("euro %s %d -> %s", (locale, value, text) => {
    expect(formatEuro(value, locale)).toBe(text);
  });

  it("fixes decimals, percents and signed days", () => {
    expect(formatFixed(1.5, "it", 2)).toBe("1,50");
    expect(formatFixed(1.5, "en", 2)).toBe("1.50");
    expect(formatPercent(0.425, "it")).toBe("43%");
    expect(formatSignedDays(-3, "en")).toBe("−3 d");
    expect(formatSignedDays(1.5, "it")).toBe("+1,5 g");
    expect(formatSignedDays(0, "it")).toBe("0 g");
    expect(formatDayCount(1, "it")).toBe("1 giorno");
    expect(formatDayCount(2.5, "en")).toBe("2.5 days");
  });
});
