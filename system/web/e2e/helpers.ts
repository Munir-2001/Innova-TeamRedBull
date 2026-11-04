import { expect, type Page } from "@playwright/test";

import { PASSWORD, USERS } from "./users";

/** Replay date used by the screen tests and screenshots (synthetic data). */
export const AS_OF = "2025-06-30";

export async function signIn(page: Page, user: keyof typeof USERS = "planner") {
  await page.goto("/login");
  await page.getByLabel("Email").fill(USERS[user].email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
}

/** Today's rows across both sections (emails first, then predicted), in page order. */
export function todayRows(page: Page) {
  return page.locator("a[data-row]");
}
