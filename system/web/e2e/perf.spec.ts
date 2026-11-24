import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { signIn, todayRows } from "./helpers";

/**
 * Today (system/ui) page load on the real-scale synthetic package (`make bench-web`; skipped otherwise).
 * Times `page.goto` until the ranked list is visible: the first load of a day (the agent builds
 * the day's run) and repeated loads (cached run). Aggregates only, written to PERF_OUT.
 * Runs on `next dev`, so the very first load also compiles the page: it is reported apart.
 */
const DAY = process.env.PERF_DAY ?? "2025-06-16";
const NEXT_DAY = process.env.PERF_NEXT_DAY ?? "2025-06-17";
const REPEAT = 10;

function p95(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.max(0, Math.ceil(0.95 * sorted.length) - 1)] ?? 0;
}

test.describe("Today page load (perf)", () => {
  test.skip(!process.env.PERF, "perf only: make bench-web");
  test.setTimeout(300_000);

  test("Today loads under the target on the real-scale package", async ({ page }) => {
    await signIn(page, "planner");
    const rows = todayRows(page);
    const load = async (day: string): Promise<number> => {
      const start = Date.now();
      await page.goto(`/ui#/?as_of=${day}`);
      await page.reload(); // a new hash alone would not reload the app
      await expect(rows.first()).toBeVisible({ timeout: 120_000 });
      return (Date.now() - start) / 1000;
    };
    const firstEver = await load(DAY); // compiles the page (next dev) + builds the day's run
    const warm: number[] = [];
    for (let k = 0; k < REPEAT; k += 1) warm.push(await load(DAY));
    const newDay = await load(NEXT_DAY); // compiled page, new day: the agent builds that run
    const result = {
      day: DAY,
      first_load_s: firstEver,
      new_day_load_s: newDay,
      warm_p50_s: [...warm].sort((a, b) => a - b)[Math.floor(warm.length / 2)],
      warm_p95_s: p95(warm),
      n: warm.length,
    };
    const out = process.env.PERF_OUT ?? path.resolve(__dirname, "../../agent/var/bench/today-web.json");
    mkdirSync(path.dirname(out), { recursive: true });
    writeFileSync(out, `${JSON.stringify(result, null, 2)}\n`);
    console.log(JSON.stringify(result));
    expect(result.warm_p95_s).toBeLessThan(5);
  });
});
