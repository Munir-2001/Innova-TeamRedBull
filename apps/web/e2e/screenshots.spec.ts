import path from "node:path";

import { expect, test } from "@playwright/test";

import { AS_OF, signIn } from "./helpers";

/** Run with SCREENSHOTS=1 (make screenshots). Synthetic data only. */
const OUT = path.resolve(__dirname, "../../../docs/screenshots", process.env.SCREENSHOT_SET ?? "phase-0.5");

/** The synthetic anchor day of the impact-events package (announced + predicted items). */
const EVENTS_AS_OF = "2025-06-16";

test.skip(!process.env.SCREENSHOTS, "screenshots run only with SCREENSHOTS=1");

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme`, () => {
    test.use({ colorScheme: theme, viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });

    test(`screens (${theme})`, async ({ page }) => {
      await signIn(page, "planner");
      const shot = async (name: string) => {
        await page.waitForLoadState("networkidle");
        await page.screenshot({ path: path.join(OUT, `${name}-${theme}.png`) });
      };

      await page.goto(`/?as_of=${EVENTS_AS_OF}`);
      await expect(page.getByRole("list", { name: "Today's items" })).toBeVisible();
      await shot("today");

      await page.goto(`/events/announced-22?as_of=${EVENTS_AS_OF}`);
      await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
      await shot("delay-event");

      await page.getByRole("button", { name: "Why this urgency?" }).click();
      await expect(page.getByTestId("assistant-source")).toHaveText("Answered by the rules");
      // the panel alone: the page around it is the event detail shot above
      const panel = page.getByRole("button", { name: "Why this urgency?" }).locator("xpath=../..");
      await page.waitForLoadState("networkidle");
      await panel.screenshot({ path: path.join(OUT, `assistant-${theme}.png`) });

      await page.goto(`/?as_of=${EVENTS_AS_OF}&demo=1`);
      await expect(page.getByRole("list", { name: "Today's items" })).toBeVisible();
      await shot("today-demo");

      await page.goto(`/orders?as_of=${AS_OF}`);
      const rows = page.getByRole("grid", { name: "PO lines" }).locator("tbody tr");
      await expect(rows.first()).toBeVisible();
      await shot("orders-at-risk");

      await rows.first().click();
      await expect(page.getByRole("dialog").getByText("Promise history")).toBeVisible();
      await page.waitForTimeout(300); // sheet slide-in
      await shot("po-line-sheet");

      await page.goto(`/followups?as_of=${AS_OF}`);
      await expect(page.getByRole("article").first()).toBeVisible();
      await shot("followups");
    });
  });
}

test.describe("narrow widths", () => {
  test.use({ reducedMotion: "reduce" });
  for (const width of [1024, 390] as const) {
    test(`today at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page, "planner");
      await page.goto(`/?as_of=${EVENTS_AS_OF}`);
      await expect(page.getByRole("list", { name: "Today's items" })).toBeVisible();
      await page.waitForLoadState("networkidle");
      await page.screenshot({ path: path.join(OUT, `today-${width}.png`), fullPage: width === 390 });
    });
  }
});
