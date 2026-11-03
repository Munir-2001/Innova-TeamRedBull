import { expect, test } from "@playwright/test";

import { AS_OF, signIn } from "./helpers";

test.describe("screens on synthetic data (replay)", () => {
  test.beforeEach(async ({ page }) => signIn(page, "admin"));

  test("Today answers the morning question and shows the replay band", async ({ page }) => {
    await page.goto(`/?as_of=${AS_OF}`);
    await expect(page.getByRole("status")).toContainText("Viewing 30/06/2025 as it looked then");
    await expect(page.getByText(/delays? announced, \d+ lines? predicted late/)).toBeVisible();
    for (const label of ["Announced", "Predicted", "High", "Medium", "Low", "Link by hand"]) {
      await expect(page.getByRole("group", { name: /^Today's counts/ }).getByRole("button", { name: new RegExp(`^${label} \\d+$`, "i") })).toBeVisible();
    }
    await expect(page.getByRole("region", { name: "Today's items" })).toBeVisible();
    await page.getByRole("link", { name: "Back to today" }).click();
    await expect(page.getByText("as it looked then")).toHaveCount(0);
    // the synthetic export ends before today: Today says so instead of showing an empty day
    await expect(page.getByText(/The data ends on/)).toBeVisible();
  });

  test("Orders at risk: table, filters, keyboard and detail sheet", async ({ page }) => {
    await page.goto(`/orders?as_of=${AS_OF}`);
    const table = page.getByRole("grid", { name: "PO lines" });
    await expect(table.locator("tbody tr").first()).toBeVisible();
    await page.getByRole("button", { name: "All open" }).click();
    await expect(page).toHaveURL(/scope=open/);
    await expect(page).toHaveURL(/as_of=2025-06-30/);

    const grid = page.getByRole("grid", { name: "PO lines" });
    await grid.focus();
    await page.keyboard.press("j");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/line=/);
    const sheet = page.getByRole("dialog");
    await expect(sheet.getByText("Promise history", { exact: true })).toBeVisible();
    await expect(sheet.getByText("Timeline", { exact: true })).toBeVisible();
    await expect(sheet.getByRole("img", { name: /Promise history/ })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page).not.toHaveURL(/line=/);
  });

  test("PO line full page and email expand", async ({ page }) => {
    await page.goto(`/orders?as_of=${AS_OF}&scope=open`);
    await page.getByRole("grid", { name: "PO lines" }).locator("tbody tr").first().click();
    await page.getByRole("dialog").getByRole("link", { name: "Open" }).click();
    await expect(page).toHaveURL(/\/orders\/[\w.-]+\?as_of=2025-06-30/);
    const show = page.getByRole("button", { name: "Show email" }).first();
    if (await show.isVisible()) {
      await show.click();
      await expect(page.getByRole("button", { name: "Hide email" }).first()).toBeVisible();
    }
  });

  test("Follow-ups: approve with undo, reject with reason, composer facts", async ({ page }) => {
    await page.goto(`/followups?as_of=${AS_OF}`);
    const cards = page.getByRole("article");
    await expect(cards.first()).toBeVisible();
    const before = await cards.count();
    expect(before).toBeGreaterThan(1);
    await cards.first().getByRole("button", { name: "Approve" }).click();
    await expect(cards).toHaveCount(before - 1);
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(cards).toHaveCount(before);

    await cards.first().getByRole("button", { name: "Edit" }).click();
    const composer = page.getByRole("dialog");
    await expect(composer.getByText("Facts used")).toBeVisible();
    await composer.getByLabel("Message").fill("Hello");
    await expect(composer.getByRole("alert")).toContainText("no longer mentions");
    await composer.getByRole("button", { name: "Cancel" }).click();

    await cards.first().getByRole("button", { name: "Reject" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Reject" }).click();
    await expect(cards).toHaveCount(before - 1);

    await page.getByRole("link", { name: /^Sent/ }).click();
    await expect(page).toHaveURL(/tab=sent/);
  });

  test("Inbox, Suppliers, supplier page and Settings", async ({ page }) => {
    await page.goto(`/inbox?as_of=${AS_OF}`);
    await expect(page.getByText(/supplier threads waiting for our answer/)).toBeVisible();

    await page.goto(`/suppliers?as_of=${AS_OF}`);
    const rows = page.getByRole("grid", { name: "Suppliers" }).locator("tbody tr");
    await expect(rows).toHaveCount(20);
    await rows.first().click();
    await expect(page).toHaveURL(/\/suppliers\/\d+/);
    await expect(page.getByText("Late rate, last 12 weeks")).toBeVisible();

    await page.goto(`/settings?as_of=${AS_OF}`);
    await expect(page.getByText("Trigger thresholds")).toBeVisible();
    await expect(page.getByText("System status")).toBeVisible();
  });

  test("Customer deliveries at risk open the PO line behind them", async ({ page }) => {
    await page.goto(`/customers?as_of=${AS_OF}`);
    await expect(page.getByText(/customer deliver(y depends|ies depend) on PO lines at risk/)).toBeVisible();
    const rows = page.getByRole("grid", { name: "Customer deliveries at risk" }).locator("tbody tr");
    await expect(rows.first()).toBeVisible();
    await rows.first().click();
    await expect(page).toHaveURL(/\/orders\?.*line=/);
    await expect(page.getByRole("dialog").getByText("Promise history")).toBeVisible();
  });

  test("keyboard shortcuts and command palette", async ({ page }) => {
    await page.goto(`/?as_of=${AS_OF}`);
    await page.keyboard.press("g");
    await page.keyboard.press("r");
    await expect(page).toHaveURL(/\/orders\?as_of=2025-06-30/);
    const palette = page.getByRole("dialog");
    await expect(async () => {
      await page.keyboard.press("ControlOrMeta+k");
      await expect(palette).toBeVisible({ timeout: 1000 });
    }).toPass();
    await palette.getByPlaceholder(/Search PO number/).fill("Suppliers");
    await palette.getByRole("option", { name: /Suppliers/ }).first().click();
    await expect(page).toHaveURL(/\/suppliers/);
  });

  test("as_of picker presets and theme toggle", async ({ page }) => {
    await page.goto(`/orders?as_of=${AS_OF}`);
    const preset = page.getByRole("button", { name: "1 week earlier" });
    await expect(async () => {
      // the first click can land before hydration on a cold dev server
      await page.getByRole("button", { name: /As of 30\/06\/2025/ }).click();
      await expect(preset).toBeVisible({ timeout: 1000 });
    }).toPass();
    await preset.click();
    await expect(page).toHaveURL(/as_of=2025-06-23/);
    await page.getByRole("radio", { name: "Dark" }).click();
    await expect(page.locator("html")).toHaveClass(/dark/);
    await page.getByRole("radio", { name: "Light" }).click();
    await expect(page.locator("html")).not.toHaveClass(/dark/);
  });

  test("component gallery renders in both themes", async ({ page }) => {
    await page.goto("/dev/ui");
    await expect(page.getByText("Component gallery")).toBeVisible();
    await expect(page.locator(".light").first()).toBeVisible();
    await expect(page.locator(".dark").first()).toBeVisible();
  });
});
