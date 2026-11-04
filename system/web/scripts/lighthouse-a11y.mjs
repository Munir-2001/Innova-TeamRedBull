// Lighthouse accessibility for Today, Orders at risk and Customer deliveries, light and dark.
// Usage: BASE_URL=http://localhost:3000 LH_EMAIL=… LH_PASSWORD=… node scripts/lighthouse-a11y.mjs
// Logs in once in a Playwright Chromium, sets the theme, and audits without storage reset.
// Prints scores only (no page content). Reports are not written to disk.
import { chromium } from "@playwright/test";
import lighthouse from "lighthouse";

const BASE = process.env.BASE_URL ?? "http://localhost:3000";
const AS_OF = process.env.AS_OF ?? "2025-06-30";
const PORT = 9333;
const PAGES = [
  ["Today", `/?as_of=${AS_OF}`],
  ["Orders at risk", `/orders?as_of=${AS_OF}`],
  ["Customer deliveries", `/customers?as_of=${AS_OF}`],
];

const context = await chromium.launchPersistentContext("", {
  args: [`--remote-debugging-port=${PORT}`],
  viewport: { width: 1440, height: 900 },
});
const page = await context.newPage();
await page.goto(`${BASE}/login`);
await page.getByLabel("Email").fill(process.env.LH_EMAIL ?? "");
await page.getByLabel("Password").fill(process.env.LH_PASSWORD ?? "");
await page.getByRole("button", { name: /sign in/i }).click();
await page.waitForURL((u) => !u.pathname.startsWith("/login"));

const results = [];
for (const theme of ["light", "dark"]) {
  await page.evaluate((t) => localStorage.setItem("theme", t), theme);
  for (const [name, path] of PAGES) {
    const run = await lighthouse(`${BASE}${path}`, {
      port: PORT,
      output: "json",
      logLevel: "error",
      onlyCategories: ["accessibility"],
      disableStorageReset: true,
      formFactor: "desktop",
      screenEmulation: { mobile: false, width: 1440, height: 900, deviceScaleFactor: 1, disabled: false },
    });
    const lhr = run.lhr;
    const failed = Object.values(lhr.audits)
      .filter((a) => a.score !== null && a.score < 1 && a.scoreDisplayMode === "binary")
      .map((a) => a.id);
    results.push({ theme, page: name, score: Math.round(lhr.categories.accessibility.score * 100), failed });
  }
}
await context.close();
for (const r of results) console.log(`${r.theme.padEnd(5)} ${r.page.padEnd(15)} ${r.score}  ${r.failed.join(", ")}`);
process.exit(results.every((r) => r.score >= 95) ? 0 : 1);
