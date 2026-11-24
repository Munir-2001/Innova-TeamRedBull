import { expect, test } from "@playwright/test";

import { signIn } from "./helpers";

/** The retired system/web screens redirect to their /ui equivalents (20 Nov 2026), day and mode kept. */
const DAY = "2025-06-16";

test("every retired screen opens its /ui equivalent", async ({ page }) => {
  await signIn(page, "admin");
  const cases: [string, RegExp, string | RegExp][] = [
    [`/?as_of=${DAY}`, /\/ui#\/\?as_of=2025-06-16$/, /Welcome back/],
    [`/orders?as_of=${DAY}&mode=with_slip`, /\/ui#\/orders\?as_of=2025-06-16&mode=with_slip$/, "Orders at risk"],
    [`/events/announced-22?as_of=${DAY}`, /\/ui#\/events\/announced-22\?as_of=2025-06-16$/, "SUP"],
    [`/customers?as_of=${DAY}`, /\/ui#\/customers\?as_of=2025-06-16$/, "Customer deliveries"],
    [`/simulation?as_of=${DAY}`, /\/ui#\/\?as_of=2025-06-16$/, /Welcome back/],
    ["/settings/assignments", /\/ui#\/settings$/, "Settings"],
  ];
  for (const [from, to, heading] of cases) {
    await page.goto(from);
    await expect(page, from).toHaveURL(to);
    if (heading !== "SUP") await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    else await expect(page.getByTestId("links-count")).toBeVisible();
  }
});

test("a retired path without a session ends on the login, then the app", async ({ page, request }) => {
  const response = await request.get("/orders", { maxRedirects: 0 });
  expect([302, 307, 308]).toContain(response.status());
  expect(response.headers().location).toContain("/ui#/orders");
  await page.goto("/customers");
  await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fui(#.*)?$/);
});

test("the old screens' data routes are gone", async ({ page }) => {
  await signIn(page, "planner");
  for (const path of ["/api/lines/x", "/api/search?q=x", "/api/emails/1", "/api/exports/today"]) {
    expect((await page.request.get(path, { maxRedirects: 0 })).status(), path).toBe(404);
  }
});
