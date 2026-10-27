import { expect, test } from "@playwright/test";

import { AS_OF, signIn } from "./helpers";

test("no console errors or warnings on any screen", async ({ page }) => {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error" || m.type() === "warning") problems.push(`${m.type()}: ${m.text().slice(0, 300)}`);
  });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message.slice(0, 300)}`));
  await signIn(page, "admin");
  for (const path of ["/", "/orders", "/followups", "/followups?tab=sent", "/inbox", "/suppliers", "/settings", "/dev/ui"]) {
    await page.goto(`${path}${path.includes("?") ? "&" : "?"}as_of=${AS_OF}`);
    await page.waitForLoadState("networkidle");
  }
  await page.goto(`/orders?as_of=${AS_OF}`);
  await page.getByRole("grid", { name: "PO lines" }).locator("tbody tr").first().click();
  await expect(page.getByRole("dialog").getByText("Promise history")).toBeVisible();
  expect([...new Set(problems)]).toEqual([]);
});
