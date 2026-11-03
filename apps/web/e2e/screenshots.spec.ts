import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { AS_OF } from "./helpers";
import { EN_COOKIE } from "./lang";
import { PASSWORD, USERS } from "./users";

/**
 * Run with SCREENSHOTS=1 (make screenshots). Synthetic data only.
 * LANG=it (default, the app's default language) or LANG=en picks the UI language of the shots
 * (LANG_UI wins, since the shell may set LANG to a system locale such as en_US.UTF-8).
 */
const LANG = process.env.LANG_UI ?? (process.env.LANG === "en" ? "en" : "it");

const SET = process.env.SCREENSHOT_SET ?? "presentation";
const OUT = path.resolve(__dirname, "../../../docs/screenshots", LANG === "en" ? SET : `${SET}-it`);

/** The few names the spec waits on, per language. */
const L = {
  it: { items: "Elementi di oggi", tree: "Albero di impatto", why: "Perché questa urgenza?", rules: "Risposta delle regole", lines: "Righe OdA", promises: "Storico delle promesse", signIn: "Accedi", nav: "Principale" },
  en: { items: "Today's items", tree: "Impact tree", why: "Why this urgency?", rules: "Answered by the rules", lines: "PO lines", promises: "Promise history", signIn: "Sign in", nav: "Main" },
}[LANG === "en" ? "en" : "it"];

test.use({ storageState: { cookies: LANG === "en" ? [EN_COOKIE] : [], origins: [] } });

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(USERS.planner.email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: L.signIn }).click();
  await expect(page.getByRole("navigation", { name: L.nav })).toBeVisible();
}

/** The synthetic anchor day of the impact-events package (announced + predicted items). */
const EVENTS_AS_OF = "2025-06-16";

test.skip(!process.env.SCREENSHOTS, "screenshots run only with SCREENSHOTS=1");

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme`, () => {
    test.use({ colorScheme: theme, viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });

    test(`screens (${theme})`, async ({ page }) => {
      await signIn(page);
      const shot = async (name: string) => {
        await page.waitForLoadState("networkidle");
        await page.screenshot({ path: path.join(OUT, `${name}-${theme}.png`) });
      };

      await page.goto(`/?as_of=${EVENTS_AS_OF}`);
      await expect(page.getByRole("region", { name: L.items })).toBeVisible();
      await shot("today");

      await page.goto(`/events/announced-22?as_of=${EVENTS_AS_OF}`);
      await expect(page.getByRole("list", { name: L.tree })).toBeVisible();
      await shot("delay-event");

      await page.getByRole("button", { name: L.why }).click();
      await expect(page.getByTestId("assistant-source")).toHaveText(L.rules);
      // the panel alone: the page around it is the event detail shot above
      const panel = page.getByRole("button", { name: L.why }).locator("xpath=../..");
      await page.waitForLoadState("networkidle");
      await panel.screenshot({ path: path.join(OUT, `assistant-${theme}.png`) });

      await page.goto(`/?as_of=${EVENTS_AS_OF}&demo=1`);
      await expect(page.getByRole("region", { name: L.items })).toBeVisible();
      await shot("today-demo");

      await page.goto(`/orders?as_of=${AS_OF}`);
      const rows = page.getByRole("grid", { name: L.lines }).locator("tbody tr");
      await expect(rows.first()).toBeVisible();
      await shot("orders-at-risk");

      await rows.first().click();
      await expect(page.getByRole("dialog").getByText(L.promises)).toBeVisible();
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
      await signIn(page);
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/?as_of=${EVENTS_AS_OF}`);
      await expect(page.getByRole("region", { name: L.items })).toBeVisible();
      await page.waitForLoadState("networkidle");
      await page.screenshot({ path: path.join(OUT, `today-${width}.png`), fullPage: width === 390 });
    });
  }
});
