import { describe, expect, it } from "vitest";

import { HOME, decideAccess, retiredTarget, safeRedirectPath } from "@/lib/access";
import { ROUTE_ROLES, canAccess, can } from "@/lib/roles";

describe("decideAccess", () => {
  it.each([
    ["/login", null, "allow"],
    ["/api/auth/session", null, "allow"],
    ["/login", "planner", "home"],
    ["/api/auth/signout", "planner", "allow"],
    ["/loginx", null, "login"],
    ["/session-ended", null, "allow"],
    ["/not-a-route", "admin", "forbidden"],
    ["/forbidden", "sales", "allow"],
    // the system/ui bundle: HTML, scripts and styles all need a session
    ["/ui", null, "login"],
    ["/ui/assets/index-abc.js", null, "login"],
    ["/ui/assets/index-abc.css", null, "login"],
    ["/ui", "planner", "allow"],
    ["/ui/assets/index-abc.js", "sales", "allow"],
    ["/uix", "planner", "forbidden"],
    ["/api/ui/events", null, "unauthorized"],
    ["/api/ui/events", "sales", "allow"], // the route handler decides (screensFor)
  ] as const)("%s as %s -> %s", (path, role, expected) => {
    expect(decideAccess(path, role)).toBe(expected);
  });
});

describe("retired screens go to their /ui equivalents", () => {
  it.each([
    ["/", "", "/ui#/"],
    ["/", "?as_of=2025-06-16", "/ui#/?as_of=2025-06-16"],
    ["/orders", "?as_of=2025-06-16&mode=with_slip", "/ui#/orders?as_of=2025-06-16&mode=with_slip"],
    ["/orders/2025-1-2-3", "", "/ui#/orders"],
    ["/events/announced-22", "?as_of=2025-06-16", "/ui#/events/announced-22?as_of=2025-06-16"],
    ["/events/predicted-3/", "?mode=announced", "/ui#/events/predicted-3"],
    ["/events/not-a-key", "", "/ui#/"],
    ["/customers", "?as_of=2025-06-16", "/ui#/customers?as_of=2025-06-16"],
    ["/simulation", "?as_of=2025-06-16", "/ui#/?as_of=2025-06-16"],
    ["/settings", "", "/ui#/settings"],
    ["/settings/assignments", "?as_of=2025-06-16", "/ui#/settings"],
    ["/orders", "?as_of=<script>&mode=x", "/ui#/orders"],
  ])("%s%s -> %s", (path, search, expected) => {
    expect(retiredTarget(path, new URLSearchParams(search))).toBe(expected);
  });

  it.each(["/ui", "/login", "/forbidden", "/api/ui/me", "/ordersx", "/session-ended"])("%s is not retired", (path) => {
    expect(retiredTarget(path, new URLSearchParams())).toBeNull();
  });
});

describe("safeRedirectPath", () => {
  it.each([
    ["/ui", "/ui"],
    ["https://evil.example/", HOME],
    ["//evil.example", HOME],
    ["/\\evil.example", HOME],
    ["/login?callbackUrl=/x", HOME],
    ["/\t/evil.example", HOME],
    ["/\n/evil.example", HOME],
    ["/loginx", "/loginx"],
    [undefined, HOME],
    [42, HOME],
  ])("%s -> %s", (input, expected) => {
    expect(safeRedirectPath(input)).toBe(expected);
  });

  it("lands on the system/ui app", () => {
    expect(HOME).toBe("/ui");
  });
});

describe("roles", () => {
  it("routes only /ui and the forbidden page, for every role", () => {
    expect(Object.keys(ROUTE_ROLES).sort()).toEqual(["/forbidden", "/ui"]);
    for (const role of ["planner", "controller", "admin", "buyer", "mrp_controller", "sales"] as const) {
      expect(canAccess("/ui", role)).toBe(true);
      expect(canAccess("/orders", role)).toBe(false);
    }
  });

  it("checks actions by capability", () => {
    expect(can({ capabilities: ["act_on_events"] }, "act_on_events")).toBe(true);
    expect(can({ capabilities: ["view_customers"] }, "act_on_events")).toBe(false);
  });
});
