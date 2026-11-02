import { expect, test } from "@playwright/test";

import { sql } from "./global-setup";
import { signIn } from "./helpers";

/** The synthetic anchor day: 5 announced delays and 40 predicted-late lines. */
const ANCHOR = "2025-06-16";
/** A synthetic day with an announced item whose email → PO link needs a planner check. */
const LINK_BY_HAND_DAY = "2025-06-19";

test.describe("Today and the delay event detail (impact events)", () => {
  test("Today ranks announced and predicted items with the summary, and filters by source", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}`);
    await expect(page.getByText("5 delays announced, 40 lines predicted late")).toBeVisible();
    for (const label of ["Announced", "Predicted", "High", "Medium", "Low", "Link by hand"]) {
      await expect(page.locator("dt", { hasText: new RegExp(`^${label}$`, "i") })).toBeVisible();
    }
    const rows = page.getByRole("list", { name: "Today's items" }).getByRole("link");
    await expect(rows).toHaveCount(45);
    await expect(rows.filter({ hasText: "our estimate" }).first()).toBeVisible();
    await expect(rows.filter({ hasText: "Announced" }).first()).toBeVisible();

    await page.getByRole("group", { name: "Source" }).getByRole("button", { name: "Announced" }).click();
    await expect(page).toHaveURL(/source=announced/);
    await expect(rows).toHaveCount(5);
    await expect(rows.filter({ hasText: "our estimate" })).toHaveCount(0);
    await expect(rows.first()).toContainText("chase + reconfirm");

    await page.getByRole("group", { name: "Source" }).getByRole("button", { name: "Predicted" }).click();
    await expect(rows).toHaveCount(40);
  });

  test("keyboard: j moves down the list and Enter opens the item", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    const rows = page.getByRole("list", { name: "Today's items" }).getByRole("link");
    await expect(rows).toHaveCount(5);
    await expect(async () => {
      await page.locator("body").press("j");
      await expect(rows.first()).toBeFocused({ timeout: 500 });
    }).toPass();
    await page.keyboard.press("j");
    await expect(rows.nth(1)).toBeFocused();
    await page.keyboard.press("k");
    await expect(rows.first()).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/events\/announced-\d+\?as_of=2025-06-16/);
  });

  test("an announced item: impact tree, late customer line, draft, and Accept is logged", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await page.getByRole("list", { name: "Today's items" }).getByRole("link").first().click();
    await expect(page).toHaveURL(/\/events\/announced-(\d+)/);
    const eventId = /announced-(\d+)/.exec(page.url())?.[1];

    const tree = page.getByRole("list", { name: "Impact tree" });
    await expect(tree).toBeVisible();
    await expect(tree.getByText("L1").first()).toBeVisible();
    await expect(tree.getByText("MRP pegging").first()).toBeVisible();
    await expect(tree.getByTestId("customer-line").filter({ hasText: /late by \d+ days?/ }).first()).toBeVisible();

    await expect(page.getByText("Draft only — never sent")).toBeVisible();
    await expect(page.getByRole("button", { name: "Copy" })).toBeVisible();
    await expect(page.getByText("Why", { exact: true })).toBeVisible();

    // Reject needs a reason: refused in the page, nothing logged.
    await page.getByRole("button", { name: "Reject" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "A reason is required to reject" })).toBeVisible();

    await page.getByLabel("Reason").fill("Customer agreed to the new date");
    await page.getByRole("button", { name: "Accept" }).click();
    await expect(page.getByText(/Accept logged · entry #\d+/)).toBeVisible();
    const log = page.getByRole("list", { name: "Decision log" });
    await expect(log.getByText("Customer agreed to the new date")).toBeVisible();
    await expect(log.getByText(/proposal chase \+ reconfirm/)).toBeVisible();

    expect(
      sql(
        `SELECT count(*) FROM audit_log WHERE entity_type = 'delay_event' AND action = 'decision_logged' AND entity_id = '${Number(eventId)}' AND details->>'planner_action' = 'accept'`,
      ),
    ).toBe("1");
  });

  test("a predicted item is labelled our estimate everywhere", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=predicted`);
    await page.getByRole("list", { name: "Today's items" }).getByRole("link").first().click();
    await expect(page).toHaveURL(/\/events\/predicted-\d+/);
    await expect(page.getByText("every date and number here is our estimate")).toBeVisible();
    await expect(page.getByText("p_late (our estimate)")).toBeVisible();
    await expect(page.getByText("Predicted arrival")).toBeVisible();
    await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
  });

  test("the mode switch reloads the item with the supplier's slip added", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await page.getByRole("list", { name: "Today's items" }).getByRole("link").first().click();
    await page.getByRole("group", { name: "Arrival mode" }).getByRole("button", { name: "With slip" }).click();
    await expect(page).toHaveURL(/mode=with_slip/);
    await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
  });

  test("a link-by-hand item hides the draft", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${LINK_BY_HAND_DAY}&source=announced`);
    const row = page.getByRole("list", { name: "Today's items" }).getByRole("link").filter({ hasText: "link by hand" });
    await expect(row).toHaveCount(1);
    await row.click();
    await expect(page.getByText(/Link by hand first/)).toBeVisible();
    await expect(page.getByText("Draft only — never sent")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Copy" })).toHaveCount(0);
  });

  test("the assistant answers why, what if and which customers from the tools", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    const first = page.getByRole("list", { name: "Today's items" }).getByRole("link").first();
    await expect(first).toContainText("High");
    await first.click();
    await expect(page).toHaveURL(/\/events\/announced-\d+/);
    const answer = page.getByTestId("assistant-answer");

    await page.getByRole("button", { name: "Why this urgency?" }).click();
    await expect(answer).toContainText("Urgency High");
    await expect(answer).toContainText("Tools used: propose_action");
    await expect(page.getByTestId("assistant-source")).toHaveText("Answered by the rules");
    await expect(page.getByText("Answers come from the engine's tools; nothing is sent.")).toBeVisible();

    // what if it arrives on its original date: no customer line late any more
    const original = await page.getByLabel("Arrival date").inputValue();
    expect(original).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    await page.getByLabel("Arrival date").fill(original);
    await page.getByRole("button", { name: "What if it arrives on…" }).click();
    await expect(answer).toContainText(new RegExp(`What if [\\d.]+ on ${original}`));
    await expect(answer).toContainText("After: 0 demands hit, 0 customer lines late");
    await expect(answer.getByRole("definition").filter({ hasText: /^accept$/ })).toBeVisible();
    await expect(answer).toContainText("Tools used: expected_arrival, impact, propose_action");

    await page.getByRole("button", { name: "Which customers are late?" }).click();
    await expect(answer).toContainText(/Customer lines late: \d+/);
    await expect(answer).toContainText(/- customer \d+, line \d+\/\d+\/\d+, due \d{4}-\d{2}-\d{2}, slack -\d+ days/);

    // free text, in Italian
    await page.getByLabel("Question").fill("Perché è alta?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(answer).toContainText("Urgenza alta (High)");
  });

  test("a controller can read an item but not decide", async ({ page }) => {
    await signIn(page, "controller");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await page.getByRole("list", { name: "Today's items" }).getByRole("link").first().click();
    await page.getByRole("button", { name: "Accept" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Only planners and admins can decide" })).toBeVisible();
  });
});
