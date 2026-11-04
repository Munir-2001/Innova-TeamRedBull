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
  // Today and the delay event detail on the synthetic anchor day (announced and predicted)
  for (const path of [
    "/?as_of=2025-06-16",
    "/?as_of=2025-06-16&source=predicted&mode=with_slip&urgency=High",
    "/events/announced-22?as_of=2025-06-16",
    "/events/predicted-1000002?as_of=2025-06-16",
    "/events/announced-34?as_of=2025-06-19&mode=with_slip",
    "/",
  ]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  // the assistant panel answers through a server action without console noise
  await page.goto("/events/announced-22?as_of=2025-06-16");
  await page.getByRole("button", { name: "Why this urgency?" }).click();
  await expect(page.getByTestId("assistant-answer")).toContainText("Tools used: propose_action");
  await page.goto(`/orders?as_of=${AS_OF}`);
  await page.getByRole("grid", { name: "PO lines" }).locator("tbody tr").first().click();
  await expect(page.getByRole("dialog").getByText("Promise history")).toBeVisible();
  expect([...new Set(problems)]).toEqual([]);
});
