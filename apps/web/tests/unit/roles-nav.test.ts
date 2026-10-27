import { describe, expect, it } from "vitest";

import { NAV_ITEMS, isActive, navFor, titleFor } from "@/lib/nav";
import { canAccess, isRole } from "@/lib/roles";

describe("roles", () => {
  it("recognises only the three roles", () => {
    expect(isRole("admin")).toBe(true);
    expect(isRole("superuser")).toBe(false);
    expect(isRole(undefined)).toBe(false);
  });

  it("restricts settings to admins", () => {
    expect(canAccess("/settings", "admin")).toBe(true);
    expect(canAccess("/settings", "planner")).toBe(false);
    expect(canAccess("/orders", "controller")).toBe(true);
  });

  it("denies routes that are not in the role table", () => {
    expect(canAccess("/new-screen", "admin")).toBe(false);
    expect(canAccess("/orders/2025-OF-1-10", "planner")).toBe(true);
  });
});

describe("nav", () => {
  it("lists every spec screen for admins and hides settings for others", () => {
    expect(navFor("admin")).toHaveLength(NAV_ITEMS.length);
    expect(navFor("planner").map((i) => i.href)).not.toContain("/settings");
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
    ["/suppliers/19010017", "Supplier"],
    ["/dev/ui", "Components"],
    ["/unknown", ""],
  ])("%s -> %s", (path, title) => expect(titleFor(path)).toBe(title));
});
