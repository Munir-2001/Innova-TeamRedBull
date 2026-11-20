import { expect, test } from "@playwright/test";

import { sql } from "./global-setup";
import { signIn } from "./helpers";

/** The demo anchor: the busiest 2025 day of announced delays in the synthetic package. */
const ANCHOR = "2025-06-16";
const ROLES = ["Announced", "Predicted", "High, customers late", "Accept"];

test.describe("Demo mode (synthetic package)", () => {
  test("replay day, the demo cases, a decision, and the reset", async ({ page }) => {
    await signIn(page, "planner");

    // demo mode starts on the anchor day
    await page.goto("/?demo=1");
    await expect(page).toHaveURL(new RegExp(`demo=1&as_of=${ANCHOR}`));
    const demo = page.getByRole("region", { name: "Demo" });
    await expect(demo.getByTestId("replay-label")).toHaveText("Replay: 16/06/2025 — our estimates on history");
    await expect(demo.getByTestId("demo-data-badge")).toHaveText("Synthetic data");
    await expect(demo.getByTestId("demo-missing")).toHaveCount(0);
    const cases = demo.getByRole("list", { name: "Demo cases" }).getByRole("link");
    await expect(cases).toHaveCount(4);
    for (const [i, role] of ROLES.entries()) await expect(cases.nth(i)).toContainText(role);
    // event keys live in the tooltip, not in the visible text; labels come from label_text
    await expect(cases.first()).toHaveAttribute("title", /^Item (announced|predicted)-\d+ of \d{2}\/\d{2}\/\d{4}$/);
    for (let i = 0; i < 4; i += 1) await expect(cases.nth(i)).not.toContainText(/(announced|predicted)-\d+/);
    await expect(cases.nth(2)).toContainText(/High: \d+ customer lines? late/);

    // pick another replay day: Today shows that day's run, demo mode stays on
    await demo.getByRole("button", { name: /Change day/ }).click();
    await page.getByRole("button", { name: /June 17th, 2025/ }).click();
    await expect(page).toHaveURL(/as_of=2025-06-17/);
    await expect(page).toHaveURL(/demo=1/);
    await expect(demo.getByTestId("replay-label")).toHaveText("Replay: 17/06/2025 — our estimates on history");
    await expect(page.getByText(/4 delays announced/)).toBeVisible();

    // each demo case opens its event detail at its own day, and Today keeps demo mode
    const hrefs = await cases.evaluateAll((links) => links.map((a) => a.getAttribute("href") ?? ""));
    expect(hrefs).toHaveLength(4);
    for (const href of hrefs) {
      expect(href).toMatch(new RegExp(`^/events/(announced|predicted)-\\d+\\?as_of=${ANCHOR}&demo=1$`));
      await page.goto(href);
      await expect(page.getByRole("heading", { name: "Impact", exact: true })).toBeVisible();
      await expect(page.getByRole("heading", { name: "Decision log" })).toBeVisible();
      const back = page.getByRole("main").getByRole("link", { name: "Today" });
      await expect(back).toHaveAttribute("href", new RegExp(`as_of=${ANCHOR}.*demo=1`));
    }
    expect(hrefs.some((h) => h.includes("/events/predicted-"))).toBe(true);
    expect(hrefs.some((h) => h.includes("/events/announced-"))).toBe(true);

    // accept the "accept" case
    const acceptHref = hrefs[3];
    const eventId = /-(\d+)\?/.exec(acceptHref)?.[1];
    await page.goto(acceptHref);
    await page.getByLabel("Reason").fill("Demo: no demand hit");
    await page.getByRole("button", { name: "Accept" }).click();
    await expect(page.getByText(/Accept logged · entry #\d+/)).toBeVisible();
    const log = page.getByRole("list", { name: "Decision log" });
    await expect(log.getByText("Demo: no demand hit")).toBeVisible();

    // back to Today on another day, then reset
    await page.getByRole("main").getByRole("link", { name: "Today" }).click();
    await expect(page).toHaveURL(/demo=1/);
    await page.goto("/?demo=1&as_of=2025-06-19");
    await expect(demo.getByTestId("replay-label")).toContainText("19/06/2025");
    await demo.getByRole("button", { name: "Reset demo" }).click();
    await expect(page).toHaveURL(new RegExp(`/\\?demo=1&as_of=${ANCHOR}$`));
    await expect(demo.getByTestId("replay-label")).toHaveText("Replay: 16/06/2025 — our estimates on history");

    // the decision is gone from the case; the audit log still has it, plus one reset marker
    await page.goto(acceptHref);
    await expect(page.getByText("No decision logged for this item yet.")).toBeVisible();
    await expect(page.getByText("Demo: no demand hit")).toHaveCount(0);
    expect(
      sql(
        `SELECT count(*) FROM audit_log WHERE entity_type = 'delay_event' AND action = 'decision_logged' AND details->>'event_id' = '${Number(eventId)}' AND entity_id = details->>'event_key' AND details->>'reason' = 'Demo: no demand hit'`,
      ),
    ).toBe("1");
    expect(Number(sql(`SELECT count(*) FROM audit_log WHERE entity_type = 'demo' AND action = 'demo_reset'`))).toBeGreaterThanOrEqual(1);
  });

  test("a controller sees the demo but cannot reset it", async ({ page }) => {
    await signIn(page, "controller");
    await page.goto(`/?demo=1&as_of=${ANCHOR}`);
    const demo = page.getByRole("region", { name: "Demo" });
    await expect(demo.getByRole("list", { name: "Demo cases" }).getByRole("link")).toHaveCount(4);
    await expect(demo.getByRole("button", { name: "Reset demo" })).toHaveCount(0);
  });

  test("a demo day outside 2025 goes back to the anchor; without demo=1 there is no demo panel", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto("/?demo=1&as_of=2024-11-04");
    await expect(page).toHaveURL(new RegExp(`demo=1&as_of=${ANCHOR}`));
    await page.goto(`/?as_of=${ANCHOR}`);
    await expect(page.getByRole("region", { name: "Demo" })).toHaveCount(0);
    await page.getByRole("link", { name: "Demo mode" }).click();
    await expect(page).toHaveURL(new RegExp(`demo=1&as_of=${ANCHOR}`));
    await expect(page.getByRole("region", { name: "Demo" })).toBeVisible();
  });
});
