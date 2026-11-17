import { describe, expect, it } from "vitest";

import { makeT } from "@/lib/i18n/translate";
import { NAV_ITEMS, isActive, navFor, titleFor } from "@/lib/nav";
import { can, canAccess, isRole } from "@/lib/roles";

describe("roles", () => {
  it("recognises the roles of both role models", () => {
    for (const role of ["planner", "controller", "admin", "buyer", "mrp_controller", "sales"]) expect(isRole(role)).toBe(true);
    expect(isRole("superuser")).toBe(false);
    expect(isRole(undefined)).toBe(false);
  });

  it("restricts settings to admins", () => {
    expect(canAccess("/settings", "admin")).toBe(true);
    expect(canAccess("/settings", "planner")).toBe(false);
    expect(canAccess("/orders", "controller")).toBe(true);
  });

  it("opens the final screens to sales and keeps settings for admins", () => {
    expect(canAccess("/customers", "sales")).toBe(true);
    expect(canAccess("/events/announced-1", "sales")).toBe(true);
    expect(canAccess("/orders", "sales")).toBe(true);
    expect(canAccess("/settings/assignments", "admin")).toBe(true);
    expect(canAccess("/settings/assignments", "mrp_controller")).toBe(false);
  });

  it("checks actions by capability, not by role name", () => {
    expect(can({ capabilities: ["act_on_events"] }, "act_on_events")).toBe(true);
    expect(can({ capabilities: ["export"] }, "act_on_events")).toBe(false);
  });

  it("denies routes that are not in the role table, including the removed v1 screens", () => {
    expect(canAccess("/new-screen", "admin")).toBe(false);
    for (const path of ["/followups", "/inbox", "/suppliers", "/suppliers/19010017", "/dev/ui"]) expect(canAccess(path, "admin")).toBe(false);
    expect(canAccess("/orders/2025-OF-1-10", "planner")).toBe(true);
  });
});

describe("nav", () => {
  it("lists every spec screen for admins and hides settings for others", () => {
    expect(navFor("admin", makeT("en"))).toHaveLength(NAV_ITEMS.length - 1);
    expect(navFor("planner", makeT("en")).map((i) => i.href)).not.toContain("/settings");
  });

  it("lists Simulation only in simulation mode, for admin and mrp_controller", () => {
    const hrefs = (role: Parameters<typeof navFor>[0], sim: boolean) => navFor(role, makeT("en"), { sim }).map((i) => i.href);
    expect(hrefs("admin", false)).not.toContain("/simulation");
    expect(hrefs("admin", true)).toContain("/simulation");
    expect(hrefs("mrp_controller", true)).toContain("/simulation");
    expect(hrefs("controller", true)).toContain("/simulation");
    for (const role of ["buyer", "planner", "sales"] as const) expect(hrefs(role, true)).not.toContain("/simulation");
    expect(navFor("admin", makeT("en"), { sim: true })).toHaveLength(NAV_ITEMS.length);
  });

  it("labels the screens in the UI language", () => {
    expect(navFor("admin", makeT("it")).map((i) => i.label)).toContain("Ordini a rischio");
    expect(navFor("admin", makeT("en"))[0].label).toBe("Today");
  });

  it.each([
    ["/", "/", true],
    ["/orders", "/", false],
    ["/orders/2025-OF-12-10", "/orders", true],
    ["/ordersx", "/orders", false],
  ])("isActive(%s, %s) = %s", (path, href, expected) => {
    expect(isActive(path, href)).toBe(expected);
  });
});

describe("titles", () => {
  it.each([
    ["/", "Today"],
    ["/orders", "Orders at risk"],
    ["/orders/2025-OF-1-10", "PO line"],
    ["/customers", "Customer deliveries"],
    ["/forbidden", "No access"],
    ["/settings/assignments", "Settings"],
    ["/simulation", "Simulation"],
    ["/unknown", ""],
  ])("%s -> %s", (path, title) => expect(titleFor(path, makeT("en"))).toBe(title));

  it("titles in Italian by default", () => {
    expect(titleFor("/", makeT())).toBe("Oggi");
    expect(titleFor("/events/announced-1", makeT("it"))).toBe("Evento di ritardo");
  });
});
