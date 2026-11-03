import { readFile } from "node:fs/promises";

import { expect, test, type Download, type Page } from "@playwright/test";

import { signIn } from "./helpers";

/** The synthetic anchor day: 5 announced delays and 40 predicted-late lines. */
const ANCHOR = "2025-06-16";
const BOM = "﻿";

async function download(page: Page, name: string): Promise<{ file: Download; body: Buffer }> {
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name, exact: true }).click()]);
  const path = await file.path();
  return { file, body: await readFile(path) };
}

test.describe("Exports (CSV and PDF)", () => {
  test("Today's list and the decision log download as CSV and PDF", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/?as_of=${ANCHOR}&source=announced`);
    await expect(page.getByRole("list", { name: "Today's items" }).getByRole("link")).toHaveCount(5);

    await page.getByRole("button", { name: "Export" }).click();
    const csv = await download(page, "Today CSV");
    expect(csv.file.suggestedFilename()).toBe(`today-${ANCHOR}.csv`);
    const text = csv.body.toString("utf-8");
    expect(text.startsWith(BOM)).toBe(true);
    const lines = text.slice(1).trim().split("\r\n");
    expect(lines[0]).toBe(
      "Rank,Source,Urgency,PO line,Item,Supplier account,Delay or estimated arrival,Customer lines late,Worst margin,Proposal,Priority,Planner decision",
    );
    expect(lines).toHaveLength(6); // the header and the 5 announced items of the filter
    expect(lines[1]).toMatch(/^1,Announced,High,O\d{12} \/\d+,/);

    await expect(page.getByRole("link", { name: "Today PDF", exact: true })).toBeVisible(); // still open
    const pdf = await download(page, "Today PDF");
    expect(pdf.file.suggestedFilename()).toBe(`today-${ANCHOR}.pdf`);
    expect(pdf.body.subarray(0, 5).toString()).toBe("%PDF-");

    // the decision log of today's real date (decisions are dated when they are logged)
    const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome" }).format(new Date());
    await page.getByLabel("From", { exact: true }).fill(today);
    await page.getByLabel("To", { exact: true }).fill(today);
    const log = await download(page, "Decision log CSV");
    expect(log.file.suggestedFilename()).toBe(`decision-log-${today}-${today}.csv`);
    expect(log.body.toString("utf-8").slice(1).split("\r\n")[0]).toBe("Event key,As of,Proposal,Planner action,Reason,Actor,Time");
    const logPdf = await download(page, "Decision log PDF");
    expect(logPdf.body.subarray(0, 5).toString()).toBe("%PDF-");

    // a reversed range shows why instead of the links
    await page.getByLabel("From", { exact: true }).fill("2025-06-30");
    await page.getByLabel("To", { exact: true }).fill("2025-06-01");
    await expect(page.getByRole("alert").filter({ hasText: "The start is after the end" })).toBeVisible();
  });

  test("the export route needs a session and checks its query", async ({ page, request }) => {
    const anonymous = await request.get(`/api/exports/today?format=csv&as_of=${ANCHOR}`, { maxRedirects: 0 });
    expect(anonymous.status()).toBe(401);
    await signIn(page, "controller");
    const bad = await page.request.get("/api/exports/today?format=xlsx");
    expect(bad.status()).toBe(400);
    const ok = await page.request.get(`/api/exports/today?format=csv&as_of=${ANCHOR}`);
    expect(ok.status()).toBe(200);
    expect(ok.headers()["content-disposition"]).toBe(`attachment; filename="today-${ANCHOR}.csv"`);
  });
});
