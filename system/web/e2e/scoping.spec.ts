import { expect, test } from "@playwright/test";

import { signIn } from "./helpers";

/**
 * Runs only in the second e2e pass (E2E_SCOPING=1: ROLE_MODEL=v2, PLANNER_SCOPING=on). The admin
 * assigns one supplier to the buyer in Settings; the buyer then sees only that supplier's items,
 * and another supplier's item is "not found"; sales sees Customer deliveries only, and the server
 * refuses every other screen's data.
 */
const ANCHOR = "2025-06-16";

test.describe.configure({ mode: "serial" });

let supplier = "";
let otherKey = "";

type Card = { key: string; supplier: string; source: string };

test("the admin assigns a supplier to a buyer", async ({ page }) => {
  await signIn(page, "admin");
  const all = (await (await page.request.get(`/api/ui/events?as_of=${ANCHOR}`)).json()) as { items: Card[]; scope: unknown };
  expect(all.scope ?? null).toBeNull(); // admins see every supplier
  const announced = all.items.filter((c) => c.source === "announced");
  supplier = announced[0].supplier;
  otherKey = announced.find((c) => c.supplier !== supplier)?.key ?? "";
  expect(supplier).toMatch(/^\d{8}$/);

  await page.goto("/ui#/settings");
  await expect(page.getByTestId("scoping-state")).toContainText("Planner scoping is on");
  const buyer = page.locator("tr[data-user]").filter({ hasText: "E2E Buyer" });
  await expect(buyer).toContainText("buyer");
  await expect(page.locator("tr[data-user]").filter({ hasText: "E2E Sales" })).toContainText("sees every supplier");
  await buyer.getByText("Edit the assignment of E2E Buyer").click();
  await buyer.getByLabel("Supplier accounts (8 digits, one per line)").fill(supplier);
  await buyer.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Assignment saved" })).toBeVisible();
  await expect(buyer.getByTestId("assigned")).toHaveText("1 suppliers, 0 buyer codes");
});

test("a buyer with scoping on sees only their suppliers", async ({ page }) => {
  await signIn(page, "buyer");
  await expect(page.getByTestId("current-role")).toHaveText("buyer");
  await page.goto(`/ui#/?as_of=${ANCHOR}`);
  const rows = page.locator("a[data-row]");
  await expect(rows.first()).toBeVisible();
  const mine = (await (await page.request.get(`/api/ui/events?as_of=${ANCHOR}`)).json()) as { items: Card[] };
  expect(mine.items.length).toBeGreaterThan(0);
  for (const card of mine.items) expect(card.supplier).toBe(supplier);

  // another supplier's item does not exist for this buyer (the agent answers 404, not 403)
  expect(otherKey).not.toBe("");
  await page.goto(`/ui#/events/${otherKey}?as_of=${ANCHOR}`);
  await expect(page.getByRole("alert")).toContainText("This item is no longer on the day's list.");
});

test("sales sees Customer deliveries only, read-only; the server refuses the rest", async ({ page }) => {
  await signIn(page, "sales");
  await expect(page.getByTestId("current-role")).toHaveText("sales");
  await expect(page).toHaveURL(/#\/customers/);
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.locator("a b")).toHaveText(["Customer deliveries"]);
  await expect(page.getByRole("heading", { level: 1, name: "Customer deliveries" })).toBeVisible();
  await page.goto(`/ui#/customers?as_of=${ANCHOR}`);
  await expect(page.locator("tr[data-row]").first()).toBeVisible();
  await expect(page.locator("tr[data-row] a")).toHaveCount(0); // no way into an event
  await expect(page.getByRole("button", { name: /Accept|Edit|Reject/ })).toHaveCount(0);

  for (const path of [`/api/ui/events?as_of=${ANCHOR}`, `/api/ui/events/${otherKey}?as_of=${ANCHOR}`, "/api/ui/admin/users", `/api/ui/confirmations?as_of=${ANCHOR}`]) {
    const response = await page.request.get(path);
    expect([response.status(), await response.json()], path).toEqual([403, { error: "forbidden" }]);
  }
  const origin = new URL(page.url()).origin;
  const decide = await page.request.post(`/api/ui/events/${otherKey}/decisions?as_of=${ANCHOR}`, { data: { planner_action: "accept", event_key: "x" }, headers: { Origin: origin } });
  expect(decide.status()).toBe(403);
  const ask = await page.request.post(`/api/ui/events/${otherKey}/assistant?as_of=${ANCHOR}`, { data: { question: "why" }, headers: { Origin: origin } });
  expect(ask.status()).toBe(403);

  await page.goto(`/ui#/orders?as_of=${ANCHOR}`);
  await expect(page.getByRole("alert")).toContainText("Your role may not do this.");
  await page.getByRole("link", { name: "Go to your start page" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Customer deliveries" })).toBeVisible();
});
