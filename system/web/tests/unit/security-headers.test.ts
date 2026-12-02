import { describe, expect, it } from "vitest";

import nextConfig, { LOGIN_CSP, SECURITY_HEADERS, UI_CSP, UI_HTML_PATHS } from "../../next.config";

describe("security headers", () => {
  it("apply to every path", async () => {
    const rules = await nextConfig.headers!();
    expect(rules[0]).toEqual({ source: "/:path*", headers: [...SECURITY_HEADERS] });
  });

  it("the system/ui app gets a strict CSP, after the general rule so it wins", async () => {
    const rules = await nextConfig.headers!();
    const index = rules.findIndex((r) => r.source === "/ui/:path*");
    expect(index).toBeGreaterThan(0);
    expect(rules[index].headers).toEqual([{ key: "Content-Security-Policy", value: UI_CSP }]);
    const directives = Object.fromEntries(UI_CSP.split("; ").map((d) => [d.split(" ")[0], d.split(" ").slice(1).join(" ")]));
    expect(directives).toEqual({
      "default-src": "'self'",
      "script-src": "'self'",
      "style-src": "'self' 'unsafe-inline'",
      "img-src": "'self' data:",
      "connect-src": "'self'",
      "frame-ancestors": "'none'",
      "base-uri": "'self'",
      "form-action": "'self'",
      "object-src": "'none'",
    });
  });

  it("only the sign-in page may send the browser to Google's sign-in", async () => {
    const rules = await nextConfig.headers!();
    expect(rules.filter((r) => r.source === "/login")).toEqual([{ source: "/login", headers: [{ key: "Content-Security-Policy", value: LOGIN_CSP }] }]);
    expect(LOGIN_CSP).toBe(SECURITY_HEADERS[0].value.replace("form-action 'self'", "form-action 'self' https://accounts.google.com"));
    expect(SECURITY_HEADERS[0].value).toContain("form-action 'self';");
  });

  it("the system/ui HTML is never cached", async () => {
    const rules = await nextConfig.headers!();
    for (const source of UI_HTML_PATHS) {
      expect(rules.filter((r) => r.source === source)).toEqual([{ source, headers: [{ key: "Cache-Control", value: "no-store" }] }]);
    }
  });

  it("/ui serves the bundle's index.html", async () => {
    expect(await nextConfig.rewrites!()).toEqual([{ source: "/ui", destination: "/ui/index.html" }]);
  });

  it("forbid framing and cross-origin referrers", () => {
    const byKey = Object.fromEntries(SECURITY_HEADERS.map((h) => [h.key, h.value]));
    expect(byKey["X-Frame-Options"]).toBe("DENY");
    expect(byKey["Content-Security-Policy"]).toContain("frame-ancestors 'none'");
    expect(byKey["X-Content-Type-Options"]).toBe("nosniff");
    expect(byKey["Referrer-Policy"]).toBe("same-origin");
  });
});
