import { describe, expect, it } from "vitest";

import { DemoCasesResponse, DemoResetResponse } from "@/lib/api/events";
import {
  canResetDemo,
  demoCaseHref,
  demoRoleLabel,
  demoTodayHref,
  inWindow,
  isDemoParam,
  replayDayHref,
  replayLabel,
  replayWindow,
  resetMessage,
  withDemo,
} from "@/lib/demo";
import { makeT } from "@/lib/i18n/translate";

const EN = makeT("en");
const IT = makeT("it");

describe("isDemoParam", () => {
  it.each([
    [{ demo: "1" }, true],
    [{ demo: ["1", "0"] }, true],
    [{ demo: "0" }, false],
    [{ demo: "true" }, false],
    [{}, false],
  ])("%j → %s", (raw, expected) => {
    expect(isDemoParam(raw)).toBe(expected);
  });
});

describe("replayWindow", () => {
  it("is 2025 when the export and today are later", () => {
    expect(replayWindow("2026-03-01", "2026-11-02")).toEqual({ start: "2025-01-01", end: "2025-12-31" });
  });

  it("never passes the export date nor today", () => {
    expect(replayWindow("2025-09-30", "2026-11-02")?.end).toBe("2025-09-30");
    expect(replayWindow("2026-03-01", "2025-07-01")?.end).toBe("2025-07-01");
  });

  it("is null when the package ends before 2025", () => {
    expect(replayWindow("2024-12-31", "2026-11-02")).toBeNull();
  });

  it("inWindow includes both ends", () => {
    const w = { start: "2025-01-01", end: "2025-12-31" };
    expect(inWindow("2025-01-01", w)).toBe(true);
    expect(inWindow("2025-12-31", w)).toBe(true);
    expect(inWindow("2024-12-31", w)).toBe(false);
    expect(inWindow("2026-01-01", w)).toBe(false);
  });
});

describe("hrefs", () => {
  it("replayDayHref sets as_of and keeps the other params", () => {
    expect(replayDayHref("/", "demo=1&as_of=2025-06-16&source=announced", "2025-06-17")).toBe(
      "/?demo=1&as_of=2025-06-17&source=announced",
    );
    expect(replayDayHref("/", "", "2025-03-03")).toBe("/?as_of=2025-03-03");
  });

  it("demo links keep demo mode and the case's own day", () => {
    expect(demoTodayHref("2025-06-16")).toBe("/?demo=1&as_of=2025-06-16");
    expect(demoCaseHref({ key: "announced-22", as_of: "2025-06-16" })).toBe("/events/announced-22?as_of=2025-06-16&demo=1");
  });

  it("withDemo adds demo=1 only when on", () => {
    expect(withDemo("/?as_of=2025-06-16", true)).toBe("/?as_of=2025-06-16&demo=1");
    expect(withDemo("/", true)).toBe("/?demo=1");
    expect(withDemo("/?as_of=2025-06-16", false)).toBe("/?as_of=2025-06-16");
  });
});

describe("labels and roles", () => {
  it("labels the replay as our estimates on history", () => {
    expect(replayLabel("2025-06-16", EN)).toBe("Replay: 16/06/2025 — our estimates on history");
    expect(replayLabel("2025-06-16", IT)).toBe("Replay: 16/06/2025 — nostre stime sullo storico");
  });

  it("has a short label per role", () => {
    const roles = ["announced", "predicted", "high_customer_impact", "accept"] as const;
    expect(roles.map((r) => demoRoleLabel(r, EN))).toEqual(["Announced", "Predicted", "High, customers late", "Accept"]);
    expect(demoRoleLabel("high_customer_impact", IT)).toBe("Alta, clienti in ritardo");
  });

  it("only planners and admins reset", () => {
    expect(canResetDemo("planner")).toBe(true);
    expect(canResetDemo("admin")).toBe(true);
    expect(canResetDemo("controller")).toBe(false);
    expect(canResetDemo("sales")).toBe(false);
  });

  it("says what a reset did", () => {
    expect(resetMessage(1, "2025-06-16", EN)).toBe("Demo reset: 1 decision hidden, back to 16/06/2025");
    expect(resetMessage(0, "2025-06-16", EN)).toBe("Demo reset: 0 decisions hidden, back to 16/06/2025");
    expect(resetMessage(2, "2025-06-16", IT)).toBe("Demo azzerata: 2 decisioni nascoste, ritorno al 16/06/2025");
  });
});

describe("demo schemas", () => {
  const demoCase = {
    role: "accept",
    label: "Accept: the delay hits no demand",
    label_text: { it: "Accetta: il ritardo non colpisce alcun fabbisogno", en: "Accept: the delay hits no demand" },
    key: "announced-25",
    event_id: 25,
    as_of: "2025-06-16",
    source: "announced",
    urgency: "Low",
    action: "accept",
    customer_lines_hit: 0,
  };

  it("parses the demo cases and refuses an unknown role", () => {
    const body = { anchor: "2025-06-16", window_start: "2025-01-01", window_end: "2025-12-31", cases: [demoCase] };
    expect(DemoCasesResponse.parse(body).cases[0].role).toBe("accept");
    expect(DemoCasesResponse.safeParse({ ...body, cases: [{ ...demoCase, role: "other" }] }).success).toBe(false);
  });

  it("parses the reset answer", () => {
    const out = { entry_id: 9, logged_at: "2026-11-02T10:00:00Z", anchor: "2025-06-16", keys: ["announced-22"], hidden: 2 };
    expect(DemoResetResponse.parse(out).hidden).toBe(2);
  });
});
