import { expect, test } from "@playwright/test";

import { sql } from "./global-setup";
import { AS_OF, signIn } from "./helpers";

// Gate 3: draft → edit → approve → audit entry (and nothing is sent: an .eml is exported).
test("a planner edits a draft, approves it, and the audit log records each step", async ({ page }) => {
  await signIn(page, "planner");
  await page.goto(`/followups?as_of=${AS_OF}`);
  const cards = page.getByRole("article");
  await expect(cards.first()).toBeVisible();
  const card = cards.last();
  const label = (await card.getAttribute("aria-label")) ?? "";
  const before = await cards.count();
  expect(before).toBeGreaterThan(0);
  const id = sql(
    `SELECT id FROM follow_up WHERE status = 'to_approve' ORDER BY priority, fired_on DESC, id DESC LIMIT 1`,
  );

  await card.getByRole("button", { name: "Edit" }).click();
  const composer = page.getByRole("dialog");
  const subject = composer.getByLabel("Subject");
  await subject.fill(`${await subject.inputValue()} (checked)`);
  await expect(composer.getByRole("alert")).toHaveCount(0); // facts still all present
  await composer.getByRole("button", { name: /Approve/ }).click();

  await expect(cards).toHaveCount(before - 1);
  await expect(page.getByRole("article", { name: label })).toHaveCount(0);
  await expect
    .poll(() => sql(`SELECT status FROM follow_up WHERE id = ${Number(id)}`))
    .toBe("sent");
  expect(sql(`SELECT subject LIKE '%(checked)' FROM follow_up WHERE id = ${Number(id)}`)).toBe("True");
  expect(
    sql(
      `SELECT string_agg(action, ',' ORDER BY id) FROM audit_log WHERE entity_type = 'follow_up' AND entity_id = '${Number(id)}'`,
    ),
  ).toBe("followup.edit,followup.approve,followup.sent");
});

test("a controller can read the queue but not approve", async ({ page }) => {
  await signIn(page, "controller");
  await page.goto(`/followups?as_of=${AS_OF}`);
  const cards = page.getByRole("article");
  await expect(cards.first()).toBeVisible();
  const before = await cards.count();
  await cards.first().getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Only planners and admins can approve or reject")).toBeVisible();
  await expect(cards).toHaveCount(before); // restored
});
