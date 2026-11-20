import { expect, test } from "@playwright/test";

import { sql } from "./global-setup";
import { signIn, todayRows } from "./helpers";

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
      await expect(page.getByRole("group", { name: /^Today's counts/ }).getByRole("button", { name: new RegExp(`^${label} \\d+$`, "i") })).toBeVisible();
    }
    const rows = todayRows(page);
    const emails = page.getByRole("region", { name: /^Today's emails/ });
    const predicted = page.getByRole("region", { name: /^Predicted late \(our estimate\)/ });
    // the emails always come first; the predicted section shows its first 10, then "Show all"
    await expect(emails.getByRole("link")).toHaveCount(5);
    await expect(predicted.getByRole("link")).toHaveCount(10);
    await expect(rows).toHaveCount(15);
    await expect(rows.first()).toHaveAccessibleName(/^High · Announced · /);
    await expect(emails.getByRole("heading", { level: 4 }).first()).toHaveText(/^High · \d+$/);
    // a collapsed group header counts the whole section ("High · 26 (10 shown)")
    const groupHeads = predicted.getByRole("heading", { level: 4 });
    const totals = (texts: string[]) => texts.map((s) => Number(/· (\d+)/.exec(s)?.[1] ?? 0)).reduce((a, b) => a + b, 0);
    await expect(groupHeads.first()).toHaveText(/^\w+ · \d+( \(\d+ shown\))?$/);
    await predicted.getByRole("button", { name: "Show all (40)" }).click();
    await expect(rows).toHaveCount(45);
    expect(totals(await groupHeads.allTextContents())).toBe(40);
    await expect(groupHeads.filter({ hasText: "shown" })).toHaveCount(0);
    await expect(predicted.getByRole("button", { name: "Show fewer" })).toBeVisible();
    await expect(rows.filter({ hasText: "our estimate" }).first()).toBeVisible();

    await page.getByRole("group", { name: "Source" }).getByRole("button", { name: "Announced" }).click();
    await expect(page).toHaveURL(/source=announced/);
    await expect(rows).toHaveCount(5);
    await expect(predicted).toHaveCount(0);
    await expect(rows.filter({ hasText: "our estimate" })).toHaveCount(0);
    await expect(rows.first()).toContainText("chase + reconfirm");
    // #12: the one-line reason under the proposal and the supplier's late share on the row
    await expect(rows.first().getByTestId("reason-line")).toHaveText(/^Needed by production order .+ customer margin −\d+ days? \(incl\. \d+ d to ship\)\.$/);
    await expect(rows.getByTestId("supplier-late").first()).toHaveText(/^late \d+%$/);

    await page.getByRole("group", { name: "Source" }).getByRole("button", { name: "Predicted" }).click();
    await expect(emails).toHaveCount(0);
    // "Show all" stays open across the filter change
    await expect(rows).toHaveCount(40);
    await predicted.getByRole("button", { name: "Show fewer" }).click();
    await expect(rows).toHaveCount(10);
  });

  test("the counters filter the list, show their state and clear", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}`);
    const counters = page.getByRole("group", { name: /^Today's counts/ });
    const rows = todayRows(page);
    await expect(rows).toHaveCount(15);
    // the controls carry visible labels
    await expect(page.getByText("Source", { exact: true })).toBeVisible();
    await expect(page.getByText("Arrival", { exact: true })).toBeVisible();

    const high = counters.getByRole("button", { name: /^High \d+$/ });
    await expect(high).toHaveAttribute("aria-pressed", "false");
    await high.click();
    await expect(page).toHaveURL(/urgency=High/);
    await expect(high).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("heading", { level: 4 }).filter({ hasText: /^(Medium|Low) ·/ })).toHaveCount(0);

    await counters.getByRole("button", { name: /^Announced \d+$/ }).click();
    await expect(page).toHaveURL(/source=announced/);
    await expect(page.getByRole("region", { name: /^Predicted late/ })).toHaveCount(0);
    await expect(page.getByRole("region", { name: /^Today's emails/ }).getByRole("link")).toHaveCount(3);

    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(page).not.toHaveURL(/urgency=|source=/);
    await expect(rows).toHaveCount(15);
    await expect(page.getByRole("button", { name: "Clear filters" })).toHaveCount(0);

    // link by hand is a filter too (none on the anchor day: the emails section says so)
    await counters.getByRole("button", { name: /^Link by hand \d+$/ }).click();
    await expect(page).toHaveURL(/link=hand/);
    await expect(rows).toHaveCount(0);
  });

  test("keyboard: j moves down the list and Enter opens the item", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    const rows = todayRows(page);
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

  test("keyboard: j crosses from the emails into the predicted section", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}`);
    const rows = todayRows(page);
    await expect(rows).toHaveCount(15);
    await expect(async () => {
      await page.locator("body").press("j");
      await expect(rows.first()).toBeFocused({ timeout: 500 });
    }).toPass();
    for (let i = 0; i < 5; i += 1) await page.keyboard.press("j");
    await expect(rows.nth(5)).toBeFocused();
    await expect(page.getByRole("region", { name: /^Predicted late/ }).getByRole("link").first()).toBeFocused();
    await page.keyboard.press("k");
    await expect(page.getByRole("region", { name: /^Today's emails/ }).getByRole("link").last()).toBeFocused();
  });

  test("an announced item: impact tree, late customer line, draft, and Accept is logged", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await todayRows(page).first().click();
    await expect(page).toHaveURL(/\/events\/announced-(\d+)/);
    const eventId = /announced-(\d+)/.exec(page.url())?.[1];

    const tree = page.getByRole("list", { name: "Impact tree" });
    await expect(tree).toBeVisible();
    await expect(tree.getByText("L1").first()).toBeVisible();
    await expect(tree.getByText("MRP pegging").first()).toBeVisible();
    await expect(tree.getByTestId("customer-line").filter({ hasText: /late by \d+ days?/ }).first()).toBeVisible();
    // #7: the margin includes T2, named next to it; #12: the supplier card, no email text by default
    await expect(tree.getByTestId("customer-line").filter({ hasText: /incl\. \d+ days? to ship \(median\)/ }).first()).toBeVisible();
    await expect(page.getByTestId("supplier-card")).toContainText("Lines > 7 days late");
    await expect(page.getByTestId("supplier-card")).toContainText("Usual re-slip (p80)");
    await expect(page.getByTestId("email-text")).toHaveCount(0);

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
        `SELECT count(*) FROM audit_log WHERE entity_type = 'delay_event' AND action = 'decision_logged' AND details->>'event_id' = '${Number(eventId)}' AND entity_id = details->>'event_key' AND details->>'planner_action' = 'accept'`,
      ),
    ).toBe("1");
  });

  test("event detail: the decision is the hero, sticky on desktop, first on mobile, with a jump to the draft", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await todayRows(page).first().click();
    await expect(page).toHaveURL(/\/events\/announced-\d+/);
    const proposal = page.getByRole("region", { name: "Proposal" });
    await expect(proposal).toContainText("chase + reconfirm");
    await expect(proposal.getByRole("button", { name: "Accept" })).toBeVisible();
    await expect(proposal.getByRole("button", { name: "Edit" })).toBeVisible();
    await expect(proposal.getByRole("button", { name: "Reject" })).toBeVisible();
    // the PO facts are one compact row, no separate card
    await expect(page.getByRole("definition").filter({ hasText: /^\+\d+ d$/ }).first()).toBeVisible();

    // sticky on desktop: still on screen at the bottom of the page
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await expect(proposal.getByRole("button", { name: "Accept" })).toBeInViewport();

    // the Draft anchor jumps to the draft box
    await page.evaluate(() => window.scrollTo(0, 0));
    await proposal.getByRole("link", { name: "Draft" }).click();
    await expect(page).toHaveURL(/#draft$/);
    await expect(page.getByText("Draft only — never sent")).toBeInViewport();

    // mobile: the decision comes before the impact
    await page.setViewportSize({ width: 390, height: 844 });
    const impact = page.getByRole("heading", { name: "Impact", exact: true });
    const proposalBox = await proposal.boundingBox();
    const impactBox = await impact.boundingBox();
    expect(proposalBox && impactBox && proposalBox.y < impactBox.y).toBe(true);
  });

  test("the supplier draft: IT/EN switch, copy and open in the mail app are logged, no send", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await todayRows(page).first().click();
    await expect(page).toHaveURL(/\/events\/announced-(\d+)/);
    const eventId = Number(/announced-(\d+)/.exec(page.url())?.[1]);
    const count = (kind: string) =>
      Number(sql(`SELECT count(*) FROM audit_log WHERE entity_type = 'delay_event' AND action = '${kind}' AND entity_id = '${eventId}'`));
    const copiedBefore = count("draft_copied");
    const openedBefore = count("draft_opened");

    // the draft starts in the supplier's language (IT / EN; English for another known one), else
    // in the UI language (English here); the switch shows the other one
    const language = page.getByRole("radiogroup", { name: "Draft language" });
    const supplierLanguage = page.getByTestId("supplier-language");
    await expect(supplierLanguage).toHaveText(/^supplier language: ([A-Z]{2}|unknown)$/);
    const first = (await supplierLanguage.textContent())?.endsWith(": IT") ? "Italiano" : "English";
    await expect(language.getByRole("radio", { name: first })).toHaveAttribute("aria-checked", "true");
    await language.getByRole("radio", { name: "English" }).click();
    await expect(page.getByTestId("draft-body")).toContainText("Dear supplier,");
    await expect(page.getByTestId("draft-subject")).toContainText(/^Order O\d{12} \/\d+:/);
    await language.getByRole("radio", { name: "Italiano" }).click();
    await expect(page.getByTestId("draft-body")).toContainText("Gentile fornitore,");
    await expect(page.getByTestId("draft-body")).toContainText(/\d{2}\/\d{2}\/\d{4}/);

    await page.getByRole("button", { name: "Copy" }).click();
    await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/^Ordine O\d{12} \/\d+:[^\n]*\n\nGentile fornitore,/);

    const mail = page.getByRole("link", { name: "Open in mail app" });
    const href = (await mail.getAttribute("href")) ?? "";
    expect(href).toMatch(/^mailto:\?subject=/);
    expect(decodeURIComponent(href)).toContain("Gentile fornitore,");
    // do not follow the mailto (no mail app in CI): fire the click handler only
    await mail.evaluate((a) => {
      a.addEventListener("click", (e) => e.preventDefault(), { once: true });
      (a as HTMLAnchorElement).click();
    });

    await expect.poll(() => count("draft_copied")).toBe(copiedBefore + 1);
    await expect.poll(() => count("draft_opened")).toBe(openedBefore + 1);
    await expect(page.getByRole("button", { name: /send/i })).toHaveCount(0);
  });

  test("a predicted item is labelled our estimate everywhere", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=predicted`);
    await todayRows(page).first().click();
    await expect(page).toHaveURL(/\/events\/predicted-\d+/);
    await expect(page.getByText("every date and number here is our estimate")).toBeVisible();
    await expect(page.getByText("Late probability (our estimate)")).toBeVisible();
    await expect(page.getByText("Predicted arrival")).toBeVisible();
    await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
  });

  test("the mode switch reloads the item with the supplier's slip added", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await todayRows(page).first().click();
    // wait for the detail: Today has an "Arrival" group too, so clicking before the navigation
    // lands switches Today's mode instead
    await expect(page).toHaveURL(/\/events\/announced-\d+/);
    await page.getByRole("group", { name: "Arrival" }).getByRole("button", { name: "With slip" }).click();
    await expect(page).toHaveURL(/mode=with_slip/);
    await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
  });

  test("a link-by-hand item hides the draft", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${LINK_BY_HAND_DAY}&source=announced`);
    const row = todayRows(page).filter({ hasText: "link by hand" });
    await expect(row).toHaveCount(1);
    await row.click();
    await expect(page.getByText(/Link by hand first/)).toBeVisible();
    await expect(page.getByText("Draft only — never sent")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Copy" })).toHaveCount(0);
  });

  test("the assistant answers why, what if and which customers from the tools", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    const first = todayRows(page).first();
    await expect(first).toHaveAccessibleName(/^High · Announced · /);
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
    await todayRows(page).first().click();
    await page.getByRole("button", { name: "Accept" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Your role can read this item but not decide" })).toBeVisible();
  });
});
