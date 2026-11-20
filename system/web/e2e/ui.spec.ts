import { expect, test } from "@playwright/test";

import { signIn } from "./helpers";

/** The system/ui app (Iadi's frontend) served at /ui/ from public/ui (make ui-build), behind the session. */
test.describe("system/ui behind the login", () => {
  test("without a session the page and its bundle redirect to the login", async ({ page, request }) => {
    await page.goto("/ui");
    await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fui$/);
    for (const path of ["/ui/index.html", "/ui/assets/index.js", "/ui/assets/index.css"]) {
      const response = await request.get(path, { maxRedirects: 0 });
      expect([302, 307], path).toContain(response.status());
      expect(response.headers().location, path).toContain("/login");
    }
    const api = await request.get("/api/ui/me", { maxRedirects: 0 });
    expect(api.status()).toBe(401);
    expect(await api.json()).toEqual({ error: "unauthorized" });
  });

  test("with a session it loads under a strict CSP, never cached, with no console error", async ({ page }) => {
    const errors: string[] = [];
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(message.text());
    });
    page.on("pageerror", (error) => errors.push(error.message));
    await signIn(page, "planner");
    const response = await page.goto("/ui");
    expect(response?.status()).toBe(200);
    const headers = response?.headers() ?? {};
    expect(headers["content-security-policy"]).toContain("script-src 'self'");
    expect(headers["content-security-policy"]).toContain("connect-src 'self'");
    expect(headers["cache-control"]).toBe("no-store");
    expect(headers["x-frame-options"]).toBe("DENY");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(errors).toEqual([]);
  });
});
