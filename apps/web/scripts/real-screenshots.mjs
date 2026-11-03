// Screenshots of every screen on the REAL data (git-ignored folder). Usage: see overnight report.
import { chromium } from "@playwright/test";

const BASE = process.env.BASE_URL ?? "http://localhost:3000";
const OUT = process.env.OUT ?? "../../docs/screenshots/real";
const AS_OF = "2025-06-30";
const SCREENS = [
  ["today", `/?as_of=${AS_OF}`],
  ["orders-at-risk", `/orders?as_of=${AS_OF}`],
  ["customer-deliveries", `/customers?as_of=${AS_OF}`],
  ["followups", `/followups?as_of=${AS_OF}`],
  ["inbox", `/inbox?as_of=${AS_OF}`],
  ["suppliers", `/suppliers?as_of=${AS_OF}`],
  ["settings", `/settings?as_of=${AS_OF}`],
];
const browser = await chromium.launch();
for (const theme of ["light", "dark"]) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: theme, reducedMotion: "reduce" });
  const page = await context.newPage();
  await page.goto(`${BASE}/login`);
  await page.getByLabel("Email").fill(process.env.LH_EMAIL ?? "");
  await page.getByLabel("Password").fill(process.env.LH_PASSWORD ?? "");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
  for (const [name, path] of SCREENS) {
    await page.goto(`${BASE}${path}`);
    await page.waitForLoadState("networkidle");
    await page.screenshot({ path: `${OUT}/${name}-${theme}.png` });
  }
  await page.goto(`${BASE}/orders?as_of=${AS_OF}`);
  await page.getByRole("grid", { name: "PO lines" }).locator("tbody tr").first().click();
  await page.getByRole("dialog").getByText("Promise history").waitFor();
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/po-line-sheet-${theme}.png` });
  await context.close();
}
await browser.close();
