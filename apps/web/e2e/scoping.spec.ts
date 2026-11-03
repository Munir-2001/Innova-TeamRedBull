import { expect, test } from "@playwright/test";

import { signIn, todayRows } from "./helpers";

/**
 * Runs only in the second e2e pass (E2E_SCOPING=1: ROLE_MODEL=v2, PLANNER_SCOPING=on). The admin
 * assigns one supplier to the buyer on Settings → Supplier assignments; the buyer then sees only
 * that supplier's items, and another supplier's item is "not found"; sales reads and cannot act.
 */
const ANCHOR = "2025-06-16";

test.describe.configure({ mode: "serial" });

let supplier = "";
let otherKey = "";

test("the admin assigns a supplier to a buyer", async ({ page }) => {
  await signIn(page, "admin");
  await page.goto(`/?as_of=${ANCHOR}&source=announced`);
  await expect(page.getByTestId("scope-note")).toHaveCount(0); // admins see every supplier
  const rows = todayRows(page);
  await expect(rows.first()).toBeVisible();
  const texts = await rows.allTextContents();
  supplier = /supplier\s*(\d{8})/i.exec(texts[0])?.[1] ?? "";
  expect(supplier).toMatch(/^\d{8}$/);
  const other = (await rows.all()).find((_, i) => !texts[i].includes(supplier));
  otherKey = /\/events\/([a-z]+-\d+)/.exec((await other?.getAttribute("href")) ?? "")?.[1] ?? "";

  await page.goto("/settings/assignments");
  await expect(page.getByTestId("scoping-state")).toHaveText(/Planner scoping is on/);
  const row = page.getByRole("row").filter({ hasText: "E2E Buyer" });
  await expect(row).toContainText("buyer");
  await expect(page.getByRole("row").filter({ hasText: "E2E Sales" })).toContainText("sees every supplier");
  await row.getByRole("button", { name: /^Supplier accounts E2E Buyer/ }).click();
  await page.getByPlaceholder("Search…").fill(supplier);
  await page.getByRole("option", { name: new RegExp(supplier) }).click();
  await page.keyboard.press("Escape");
  await expect(row.getByRole("button", { name: /^Supplier accounts E2E Buyer: 1 supplier$/ })).toBeVisible();
  await row.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Assignment saved")).toBeVisible();
});

test("a buyer with scoping on sees only their suppliers", async ({ page }) => {
  await signIn(page, "buyer");
  await expect(page.getByTestId("current-role")).toHaveText("buyer");
  await page.goto(`/?as_of=${ANCHOR}`);
  await expect(page.getByTestId("scope-note")).toContainText("1 supplier accounts");
  const rows = todayRows(page);
  await expect(rows.first()).toBeVisible();
  for (const text of await rows.allTextContents()) expect(text).toContain(supplier);

  // another supplier's item does not exist for this buyer (the agent answers 404, not 403)
  expect(otherKey).not.toBe("");
  await page.goto(`/events/${otherKey}?as_of=${ANCHOR}`);
  await expect(page.getByRole("heading", { name: "This page could not be found." })).toBeVisible();
});

test("sales reads an item but cannot act", async ({ page }) => {
  await signIn(page, "sales");
  await expect(page.getByTestId("current-role")).toHaveText("sales");
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: /^Follow-ups/ })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: /^Customer deliveries/ })).toBeVisible();
  await page.goto(`/?as_of=${ANCHOR}&source=announced`);
  await expect(page.getByTestId("scope-note")).toHaveCount(0);
  await todayRows(page).first().click();
  await page.getByRole("button", { name: "Accept" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Your role can read this item but not decide" })).toBeVisible();
});
