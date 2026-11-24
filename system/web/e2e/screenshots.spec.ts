import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { EN_COOKIE } from "./lang";
import { PASSWORD, USERS } from "./users";

/**
 * Run with SCREENSHOTS=1 (make screenshots). Synthetic data only. LANG=it (default) or LANG=en
 * picks the UI language (LANG_UI wins, since the shell may set LANG to a system locale). The app
 * is system/ui at /ui (light theme only).
 */
const LANG = process.env.LANG_UI ?? (process.env.LANG === "en" ? "en" : "it");
const SET = process.env.SCREENSHOT_SET ?? "presentation";
const OUT = path.resolve(__dirname, "../../../docs/screenshots", LANG === "en" ? SET : `${SET}-it`);
const L = {
  it: { signIn: "Accedi", nav: "Principale", why: "Perché questa proposta?", heron: "Apri l'assistente Airone" },
  en: { signIn: "Log in", nav: "Main", why: "Why this proposal?", heron: "Open the Airone assistant" },
}[LANG === "en" ? "en" : "it"];
const DAY = "2025-06-16";

test.use({ storageState: { cookies: LANG === "en" ? [EN_COOKIE] : [], origins: [] }, viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
test.skip(!process.env.SCREENSHOTS, "screenshots run only with SCREENSHOTS=1");

async function shot(page: Page, name: string) {
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
}

test("screens", async ({ page }) => {
  await page.goto("/login");
  await shot(page, "login");
  await page.getByLabel("Email").fill(USERS.admin.email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: L.signIn }).click();
  await expect(page.getByRole("navigation", { name: L.nav })).toBeVisible();

  await page.goto(`/ui#/?as_of=${DAY}`);
  await expect(page.locator("a[data-row]").first()).toBeVisible();
  await shot(page, "today");

  await page.goto(`/ui#/events/announced-22?as_of=${DAY}`);
  await expect(page.getByTestId("links-count")).toBeVisible();
  await shot(page, "delay-event");
  await page.getByRole("button", { name: L.heron }).click();
  await page.getByRole("button", { name: L.why }).click();
  await expect(page.getByTestId("assistant-answer")).toBeVisible();
  await page.getByTestId("assistant-answer").screenshot({ path: path.join(OUT, "assistant.png") });

  for (const [hash, name] of [
    [`#/orders?as_of=${DAY}`, "orders-at-risk"],
    [`#/suppliers?as_of=${DAY}`, "supplier-analysis"],
    [`#/customers?as_of=${DAY}`, "customer-deliveries"],
    ["#/settings", "settings"],
  ] as const) {
    await page.goto(`/ui${hash}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await shot(page, name);
  }
});
