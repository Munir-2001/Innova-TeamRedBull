import { describe, expect, it } from "vitest";

import { makeT } from "@/lib/i18n/translate";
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
    expect(navFor("admin", makeT("en"))).toHaveLength(NAV_ITEMS.length);
    expect(navFor("planner", makeT("en")).map((i) => i.href)).not.toContain("/settings");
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
    ["/suppliers/19010017", "Supplier"],
    ["/dev/ui", "Components"],
    ["/unknown", ""],
  ])("%s -> %s", (path, title) => expect(titleFor(path, makeT("en"))).toBe(title));

  it("titles in Italian by default", () => {
    expect(titleFor("/", makeT())).toBe("Oggi");
    expect(titleFor("/events/announced-1", makeT("it"))).toBe("Evento di ritardo");
  });
});
