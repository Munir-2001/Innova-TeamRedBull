import { describe, expect, it } from "vitest";

import { agentExportPath, defaultRange, exportHref, parseExportQuery, rangeError } from "@/lib/exports";

const TODAY = "2026-11-03";
const q = (s: string) => new URLSearchParams(s);

describe("export range", () => {
  it.each([
    ["2025-06-01", "2025-06-30", null],
    ["2025-06-30", "2025-06-30", null],
    ["2025-06-30", "2025-06-01", "order"],
    ["2025-06-01", "2027-01-01", "future"],
    ["2024-01-01", "2025-06-01", "long"],
    ["2025-01-01", "2026-01-01", null],
    ["2025-02-30", "2025-03-01", "invalid"],
    ["", "2025-03-01", "invalid"],
  ])("%s .. %s -> %s", (start, end, expected) => {
    expect(rangeError(start, end, TODAY)).toBe(expected);
  });

  it("defaults to the last 30 days up to as_of", () => {
    expect(defaultRange("2025-06-30")).toEqual({ start: "2025-06-01", end: "2025-06-30" });
  });
});

describe("export queries", () => {
  it("parses Today with the filters, dropping unknown values", () => {
    expect(parseExportQuery("today", q("format=pdf&as_of=2025-06-16&mode=with_slip&source=predicted&urgency=High&urgency=Bogus"), TODAY)).toEqual({
      kind: "today",
      format: "pdf",
      asOf: "2025-06-16",
      mode: "with_slip",
      source: "predicted",
      urgency: ["High"],
    });
    expect(parseExportQuery("today", q("format=csv&mode=x&source=y&as_of=2999-01-01"), TODAY)).toEqual({
      kind: "today",
      format: "csv",
      asOf: TODAY,
      mode: "announced",
      source: "all",
      urgency: [],
    });
  });

  it("refuses an unknown format, kind or a bad range", () => {
    expect(parseExportQuery("today", q("format=xlsx"), TODAY)).toBeNull();
    expect(parseExportQuery("other", q("format=csv"), TODAY)).toBeNull();
    expect(parseExportQuery("decisions", q("format=csv&start=2025-06-30&end=2025-06-01"), TODAY)).toBeNull();
    expect(parseExportQuery("decisions", q("format=csv&start=2025-06-01&end=2025-06-30"), TODAY)).toEqual({
      kind: "decisions",
      format: "csv",
      start: "2025-06-01",
      end: "2025-06-30",
    });
  });

  it("builds the web link and the agent path in the UI language", () => {
    const today = { kind: "today", format: "csv", asOf: "2025-06-16", mode: "announced", source: "all", urgency: ["High", "Low"] } as const;
    expect(exportHref({ ...today, urgency: [...today.urgency] })).toBe("/api/exports/today?format=csv&as_of=2025-06-16&urgency=High&urgency=Low");
    expect(agentExportPath({ ...today, urgency: [...today.urgency] }, "it")).toBe(
      "/ui/exports/today.csv?lang=it&as_of=2025-06-16&mode=announced&source=all&urgency=High&urgency=Low",
    );
    const slip = { kind: "today", format: "pdf", asOf: "2025-06-16", mode: "with_slip", source: "predicted", urgency: [] } as const;
    expect(exportHref({ ...slip, urgency: [] })).toBe("/api/exports/today?format=pdf&as_of=2025-06-16&mode=with_slip&source=predicted");
    const log = { kind: "decisions", format: "pdf", start: "2025-06-01", end: "2025-06-30" } as const;
    expect(exportHref(log)).toBe("/api/exports/decisions?format=pdf&start=2025-06-01&end=2025-06-30");
    expect(agentExportPath(log, "en")).toBe("/ui/exports/decisions.pdf?lang=en&start=2025-06-01&end=2025-06-30");
  });
});
