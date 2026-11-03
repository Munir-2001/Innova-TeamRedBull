import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { signIn, todayRows } from "./helpers";

/** The synthetic anchor day (announced and predicted items). */
const ANCHOR = "2025-06-16";

/** axe on WCAG 2 A/AA rules (colour contrast included); a violation lists its rule and nodes. */
async function violations(page: Page) {
  await page.waitForLoadState("networkidle");
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return result.violations.map((v) => ({ rule: v.id, impact: v.impact, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
}

test.describe("accessibility (axe, WCAG 2.1 AA)", () => {
  for (const scheme of ["light", "dark"] as const) {
    test(`Today and the event detail have no violations (${scheme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
      await signIn(page, "planner");
      await page.goto(`/?as_of=${ANCHOR}`);
      await expect(todayRows(page).first()).toBeVisible();
      expect(await violations(page)).toEqual([]);

      await page.goto(`/events/announced-22?as_of=${ANCHOR}`);
      await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });
  }

  test("Today at 390 px: no rail, the menu opens the navigation, no horizontal scroll", async ({ page }) => {
    await signIn(page, "planner");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`/?as_of=${ANCHOR}`);
    await expect(todayRows(page).first()).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" })).toBeHidden();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.getByRole("button", { name: "Open the menu" }).click();
    const menu = page.getByRole("navigation", { name: "Menu" });
    await menu.getByRole("link", { name: "Orders at risk" }).click();
    await expect(page).toHaveURL(/\/orders/);
  });
});
