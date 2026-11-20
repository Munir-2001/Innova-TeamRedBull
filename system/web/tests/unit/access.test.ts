import { describe, expect, it } from "vitest";

import { decideAccess, safeRedirectPath } from "@/lib/access";

describe("decideAccess", () => {
  it.each([
    ["/", null, "login"],
    ["/orders", null, "login"],
    ["/login", null, "allow"],
    ["/api/auth/session", null, "allow"],
    ["/login", "planner", "home"],
    ["/api/auth/signout", "planner", "allow"],
    ["/orders", "planner", "allow"],
    ["/settings", "planner", "forbidden"],
    ["/settings/users", "controller", "forbidden"],
    ["/settings", "admin", "allow"],
    ["/settingsx", "planner", "forbidden"],
    ["/loginx", null, "login"],
    ["/session-ended", null, "allow"],
    ["/api/lines", null, "unauthorized"],
    ["/api/lines", "planner", "allow"],
    ["/not-a-route", "admin", "forbidden"],
    // the system/ui bundle: HTML, scripts and styles all need a session
    ["/ui", null, "login"],
    ["/ui/assets/index-abc.js", null, "login"],
    ["/ui/assets/index-abc.css", null, "login"],
    ["/ui", "planner", "allow"],
    ["/ui/assets/index-abc.js", "sales", "allow"],
    ["/uix", "planner", "forbidden"],
    ["/api/ui/events", null, "unauthorized"],
  ] as const)("%s as %s -> %s", (path, role, expected) => {
    expect(decideAccess(path, role)).toBe(expected);
  });
});

describe("safeRedirectPath", () => {
  it.each([
    ["/orders?as_of=2025-06-01", "/orders?as_of=2025-06-01"],
    ["https://evil.example/", "/"],
    ["//evil.example", "/"],
    ["/\\evil.example", "/"],
    ["/login?callbackUrl=/x", "/"],
    ["/\t/evil.example", "/"],
    ["/\n/evil.example", "/"],
    ["/loginx", "/loginx"],
    [undefined, "/"],
    [42, "/"],
  ])("%s -> %s", (input, expected) => {
    expect(safeRedirectPath(input)).toBe(expected);
  });
});
