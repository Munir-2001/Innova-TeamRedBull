import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { sql } from "./global-setup";
import { signIn } from "./helpers";
import { PASSWORD, USERS } from "./users";

/** The synthetic anchor day (announced and predicted items). */
const ANCHOR = "2025-06-16";
/** An announced item of the anchor day with customer lines late (generated test data). */
const EVENT = "announced-22";
/** A synthetic day with an announced item whose email → PO link needs a planner check. */
const LINK_BY_HAND_DAY = "2025-06-19";

type Card = { key: string; source: string; link_by_hand: boolean; estimated: boolean; group?: string; priority: number };
type Events = { items: Card[]; summary: { announced: number; predicted: number; by_urgency: Record<string, number> } };

async function eventsOf(page: Page, day: string): Promise<Events> {
  const response = await page.request.get(`/api/ui/events?as_of=${day}`);
  expect(response.status()).toBe(200);
  return (await response.json()) as Events;
}

/** axe on WCAG 2 A/AA rules (colour contrast included), light theme. */
async function violations(page: Page) {
  await page.waitForLoadState("networkidle");
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return result.violations.map((v) => ({ rule: v.id, impact: v.impact, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
}

/** The system/ui app (Iadi's frontend) served at /ui/ from public/ui (make ui-build), behind the session. */
test.describe("system/ui behind the login", () => {
  test("without a session the page and its bundle redirect to the login", async ({ page, request }) => {
    await page.goto("/ui");
    await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fui(#.*)?$/);
    for (const path of ["/ui/index.html", "/ui/assets/index.js", "/ui/assets/index.css"]) {
      const response = await request.get(path, { maxRedirects: 0 });
      expect([302, 307], path).toContain(response.status());
      expect(response.headers().location, path).toContain("/login");
    }
    const api = await request.get("/api/ui/me", { maxRedirects: 0 });
    expect(api.status()).toBe(401);
    expect(await api.json()).toEqual({ error: "unauthorized" });
  });

  test("with a session it loads under a strict CSP, never cached, with no console error", async ({ page }) => {
    const errors: string[] = [];
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(message.text());
    });
    page.on("pageerror", (error) => errors.push(error.message));
    await signIn(page, "planner");
    const response = await page.goto("/ui");
    expect(response?.status()).toBe(200);
    const headers = response?.headers() ?? {};
    expect(headers["content-security-policy"]).toContain("script-src 'self'");
    expect(headers["content-security-policy"]).toContain("connect-src 'self'");
    expect(headers["cache-control"]).toBe("no-store");
    expect(headers["x-frame-options"]).toBe("DENY");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(errors).toEqual([]);
  });

  test("Supplier follow-up shows the engine's items of the day in Iadi's tabs, with their marks", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/ui#/?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1, name: /Welcome back/ })).toBeVisible();
    await expect(page.getByLabel("Day")).toHaveValue(ANCHOR);
    await expect(page.getByRole("note")).toContainText("Generated test data");
    const { items, summary } = await eventsOf(page, ANCHOR);
    expect(items.length).toBe(summary.announced + summary.predicted);
    const rows = page.locator("a[data-row]");
    await expect(rows.first()).toBeVisible();
    let shown = 0;
    let estimates = 0;
    for (const tab of await page.getByRole("tablist", { name: "Case status" }).getByRole("tab").all()) {
      await tab.click();
      shown += await rows.count();
      estimates += await rows.filter({ hasText: "our estimate" }).count();
    }
    expect(shown).toBe(items.length);
    expect(estimates).toBe(items.filter((c) => c.estimated).length);
    // the live app has none of the demo's controls
    for (const name of [/Time pass/, /Reset demo/]) await expect(page.getByRole("button", { name })).toHaveCount(0);
    expect(await violations(page)).toEqual([]);
  });

  test("a day after the data is refused with a way back; no browser-clock default", async ({ page }) => {
    await signIn(page, "planner");
    const me = (await (await page.request.get("/api/ui/me")).json()) as { default_as_of: string; max_as_of: string; locale: string };
    expect(me.locale).toBe("en");
    expect(me.default_as_of <= me.max_as_of).toBe(true);
    expect((await page.request.get("/api/ui/events")).status()).toBe(400);
    const late = await page.request.get("/api/ui/events?as_of=2099-01-01");
    expect(late.status()).toBe(422);
    expect(await late.json()).toEqual({ error: "after_data" });
    await page.goto("/ui#/?as_of=2099-01-01");
    await expect(page.getByRole("alert")).toContainText("This day is after the data");
    await page.getByRole("link", { name: /^Go to / }).click();
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  test("an event opens with its impact tree and no draft call; accept adds one decision row by the signed-in user", async ({ page }) => {
    const draftCalls: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/draft")) draftCalls.push(request.url());
    });
    await signIn(page, "planner");
    await page.goto(`/ui#/?as_of=${ANCHOR}`);
    await expect(page.locator("a[data-row]").first()).toBeVisible();
    await page.goto(`/ui#/events/${EVENT}?as_of=${ANCHOR}`);
    const tree = page.getByRole("list", { name: "Component → production → customer" });
    await expect(tree).toBeVisible();
    const links = (await (await page.request.get(`/api/ui/events/${EVENT}/links?as_of=${ANCHOR}`)).json()) as { total: number };
    await expect(page.getByTestId("links-count")).toHaveText(new RegExp(`of ${links.total}\\s*$`));
    await expect(page.getByTestId("nothing-sent")).toBeVisible();
    await expect(page.getByTestId("stock-line")).toBeVisible(); // the e2e agent runs STOCK_MODE=on
    // customer lines: the server's counts over all links; Cyberplan's proposal in its own section
    const counts = (await (await page.request.get(`/api/ui/events/${EVENT}/links?as_of=${ANCHOR}`)).json()) as { customer_lines_total: number; customer_lines_late: number };
    await expect(page.getByTestId("customer-lines-caption")).toContainText(`late: ${counts.customer_lines_late} of ${counts.customer_lines_total}`);
    const mrp = (await (await page.request.get(`/api/ui/events/${EVENT}/mrp?as_of=${ANCHOR}`)).json()) as { orders: number; with_proposal: number };
    await expect(page.getByTestId("mrp-count")).toHaveText(`with a proposal: ${mrp.with_proposal} of ${mrp.orders} production orders`);
    // SHOW_EMAIL_TEXT is off in e2e: no email box, and the route answers not_found
    await expect(page.getByTestId("email-box")).toHaveCount(0);
    const text = await page.request.get(`/api/ui/events/${EVENT}/email-text?as_of=${ANCHOR}`);
    expect([text.status(), await text.json()]).toEqual([404, { error: "not_found" }]);
    expect(await violations(page)).toEqual([]);
    expect(draftCalls).toEqual([]);

    const log = page.locator("li[data-decision]");
    await expect(page.getByRole("region", { name: "Decision log" }).getByRole("status")).toHaveCount(0);
    const before = await log.count();
    await page.getByRole("button", { name: "Approve" }).click();
    await expect(page.getByText("Decision recorded")).toBeVisible();
    await expect(log).toHaveCount(before + 1);
    await expect(log.last()).toContainText(USERS.planner.email);
    await expect(log.last()).toContainText("No impact found");

    // the draft comes on the click only, as a draft: copy / open, nothing else
    await page.getByRole("button", { name: "Show draft" }).click();
    await expect(page.getByRole("textbox", { name: "Draft text" })).not.toHaveValue("");
    expect(draftCalls).toHaveLength(1);
    await expect(page.getByRole("button", { name: "Copy draft" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Open in mail app" })).toBeVisible();
  });

  test("a link to check by hand: the mark, the impact, no draft", async ({ page }) => {
    await signIn(page, "planner");
    const { items } = await eventsOf(page, LINK_BY_HAND_DAY);
    const byHand = items.find((c) => c.link_by_hand);
    expect(byHand).toBeDefined();
    await page.goto(`/ui#/events/${byHand!.key}?as_of=${LINK_BY_HAND_DAY}`);
    await expect(page.getByTestId("no-draft")).toBeVisible();
    await expect(page.getByRole("button", { name: "Show draft" })).toHaveCount(0);
    await expect(page.getByTestId("links-count")).toBeVisible();
  });

  test("a POST without a same-origin Origin or with a client actor is refused", async ({ page }) => {
    await signIn(page, "planner");
    const url = `/api/ui/events/${EVENT}/decisions?as_of=${ANCHOR}`;
    const detail = (await (await page.request.get(`/api/ui/events/${EVENT}?as_of=${ANCHOR}`)).json()) as { event_key: string };
    const body = { planner_action: "accept", event_key: detail.event_key };
    const foreign = await page.request.post(url, { data: body, headers: { Origin: "https://evil.example" } });
    expect([foreign.status(), await foreign.json()]).toEqual([403, { error: "forbidden" }]);
    const origin = new URL(page.url()).origin;
    const actor = await page.request.post(url, { data: { ...body, actor: "boss@innova.example" }, headers: { Origin: origin } });
    expect([actor.status(), await actor.json()]).toEqual([400, { error: "bad_body" }]);
    const form = await page.request.post(url, { form: { planner_action: "accept" }, headers: { Origin: origin } });
    expect(form.status()).toBe(403);
  });

  test("a day the agent is still computing shows 'Computing this day…', then its items (#51)", async ({ page }) => {
    await signIn(page, "planner");
    // the real route: never waits for the run, starts it and answers a state
    const real = await page.request.get(`/api/ui/day-status?as_of=${ANCHOR}&mode=with_slip`);
    expect(real.status()).toBe(200);
    expect(["ready", "computing"]).toContain(((await real.json()) as { state: string }).state);
    expect((await page.request.get("/api/ui/day-status")).status()).toBe(400);
    // a slow day, played by the first two answers of the status route
    let held = 2;
    await page.route("**/api/ui/day-status?*", async (route) => {
      if (held-- > 0) return route.fulfill({ json: { as_of: ANCHOR, mode: "announced", state: "computing" } });
      return route.continue();
    });
    await page.goto(`/ui#/orders?as_of=${ANCHOR}`);
    await expect(page.locator(".board-empty[role=status]")).toContainText("Computing this day (16/06/2025)…");
    await expect(page.locator("div[data-row]").first()).toBeVisible();
    await expect(page.getByText(/Computing this day/)).toHaveCount(0);
    expect(held).toBeLessThan(0); // asked again until the agent said ready
  });

  test("Orders at risk lists every item of the day by priority, with the summary's counts", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/ui#/orders?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1, name: "Orders at risk" })).toBeVisible();
    const { items, summary } = await eventsOf(page, ANCHOR);
    const rows = page.locator("div[data-row]");
    await expect(rows).toHaveCount(items.length);
    const top = [...items].sort((a, b) => b.priority - a.priority)[0];
    await expect(rows.first()).toHaveAttribute("data-row", top.key);
    await expect(page.locator('div[data-source="announced"]')).toHaveCount(summary.announced);
    await expect(page.locator('div[data-source="predicted"]')).toHaveCount(summary.predicted);
    await expect(page.locator('[data-tile="total"] b')).toHaveText(String(summary.announced + summary.predicted));
    expect(await violations(page)).toEqual([]);
    // a row opens, then its case, and the navigation keeps the day
    await rows.first().locator("button.rk-row").click();
    await rows.first().getByRole("link", { name: /Open the case/ }).click();
    await expect(page).toHaveURL(new RegExp(`#/events/${top.key}\\?as_of=${ANCHOR}$`));
    await expect(page.getByTestId("links-count")).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Supplier follow-up" })).toHaveAttribute("href", `#/?as_of=${ANCHOR}`);
  });

  test("the assistant on the event answers from the engine's tools (rules, fake provider)", async ({ page }) => {
    await signIn(page, "planner");
    // her heron floats; with reduced motion it stands still (and can be clicked)
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(`/ui#/events/${EVENT}?as_of=${ANCHOR}`);
    await page.getByRole("button", { name: "Open the Airone assistant" }).click();
    const panel = page.getByRole("region", { name: "Ask about this delay" });
    await expect(panel).toBeVisible();
    await panel.getByRole("button", { name: "Why this proposal?" }).click();
    await expect(panel.getByTestId("assistant-answer")).toContainText("Tools used:");
    await expect(panel.getByTestId("assistant-source")).toContainText("Answered by the rules");
    await panel.getByRole("button", { name: /What if it arrives/ }).click();
    await expect(panel.getByTestId("assistant-answer")).toBeVisible();
    expect(await violations(page)).toEqual([]);
  });

  test("Supplier analysis: the agent's per-supplier numbers of the day, and a profile with the day's delays", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/ui#/suppliers?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1, name: "Supplier analysis" })).toBeVisible();
    const data = (await (await page.request.get(`/api/ui/suppliers?as_of=${ANCHOR}`)).json()) as { total: number; items: { supplier: string }[] };
    expect(data.items.length).toBeGreaterThan(0);
    const rows = page.locator("a[data-supplier]");
    await expect(rows).toHaveCount(data.items.length);
    expect(await violations(page)).toEqual([]);
    await rows.first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`#/suppliers/[^?]+\\?as_of=${ANCHOR}$`));
  });

  test("Customer deliveries: the engine's links by customer line, read-only, with the API's counts", async ({ page }) => {
    await signIn(page, "planner");
    await page.goto(`/ui#/customers?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1, name: "Customer deliveries" })).toBeVisible();
    const data = (await (await page.request.get(`/api/ui/customers?as_of=${ANCHOR}`)).json()) as { total: number; late: number; items: { late: boolean }[] };
    expect(data.total).toBeGreaterThan(0);
    const rows = page.locator("tr[data-row]");
    await expect(rows).toHaveCount(data.items.length);
    await expect(page.locator('tr[data-late="true"]')).toHaveCount(data.items.filter((l) => l.late).length);
    await expect(page.locator('[data-tile="late"] b')).toHaveText(String(data.late));
    await expect(page.getByTestId("read-only")).toBeVisible();
    await expect(page.getByRole("columnheader", { name: /Margin/ })).toContainText("our estimate");
    expect(await violations(page)).toEqual([]);
    // a planner opens the delay behind the first line
    await rows.first().getByRole("link").first().click();
    await expect(page.getByTestId("links-count")).toBeVisible();
  });

  test("Confirmations: the nightly check's verdicts in three tabs, PO vs confirmation values", async ({ page }) => {
    await signIn(page, "planner");
    const me = (await (await page.request.get("/api/ui/me")).json()) as { max_as_of: string };
    const day = me.max_as_of;
    type Confirmations = { available: boolean; counts: Record<string, number>; not_confirmation: number; items: { section: string; fields: string[] }[] };
    const data = (await (await page.request.get(`/api/ui/confirmations?as_of=${day}`)).json()) as Confirmations;
    // the synthetic store (global-setup): one order as ordered, four with one field off, one unclear
    expect(data.available).toBe(true);
    expect(data.counts).toEqual({ mismatched: 4, to_check: 1, matched: 1 });
    expect(data.not_confirmation).toBe(1);
    expect(data.items.flatMap((i) => i.fields).sort()).toEqual(["date", "item", "price", "quantity"]);
    await page.goto(`/ui#/confirmations?as_of=${day}`);
    await expect(page.getByRole("heading", { level: 1, name: "Confirmations" })).toBeVisible();
    const tabs = page.getByRole("tablist", { name: "Confirmation status" });
    await expect(tabs.getByRole("tab", { name: /Mismatched/ })).toHaveAttribute("aria-selected", "true");
    await expect(page.locator('tr[data-section="mismatched"]')).toHaveCount(4);
    await expect(page.locator('tr[data-section="mismatched"] li[data-field="quantity"]')).toContainText("→");
    expect(await violations(page)).toEqual([]);
    // the suggested reply: the plan's why lines and the draft (fake provider: the template)
    await page.locator('tr[data-section="mismatched"]').first().getByRole("button", { name: /Suggested reply/ }).click();
    await expect(page.locator(".reply-why li").first()).toBeVisible();
    await expect(page.getByTestId("reply-draft").getByRole("textbox", { name: "Draft text" })).toHaveValue(/Gentile fornitore|Dear supplier/);
    // the confirmation flow (30 Nov 2026): record the supplier's values of a difference, then undo
    // it (state back where it was, so the run can repeat); each click is one row in our table
    const quantity = page.locator('tr[data-section="mismatched"]').filter({ has: page.locator('li[data-field="quantity"]') });
    await expect(quantity.getByTestId("status-chip")).toHaveText("Differs");
    await quantity.getByRole("button", { name: /Record supplier's values/ }).click();
    await page.getByRole("group", { name: /Record what the supplier confirmed/ }).getByRole("button", { name: "Record" }).click();
    await expect(quantity.getByTestId("status-chip")).toHaveText("Confirmed (by planner)");
    await quantity.getByRole("button", { name: /Undo/ }).click();
    await expect(quantity.getByTestId("status-chip")).toHaveText("Differs");
    await tabs.getByRole("tab", { name: /Matched/ }).click();
    await expect(page.locator('tr[data-section="matched"]')).toHaveCount(1);
    // recorded without a planner (CONFIRMATIONS_AUTO_RECORD, default on)
    await expect(page.locator('tr[data-section="matched"]').getByTestId("status-chip")).toHaveText("Confirmed (automatic)");
    await tabs.getByRole("tab", { name: /To check/ }).click();
    await expect(page.getByTestId("reason")).toContainText("order number");
  });

  test("Settings (admin): users and roles", async ({ page }) => {
    await signIn(page, "admin");
    await page.goto("/ui#/settings");
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
    const users = page.locator("tr[data-user]");
    await expect(users.filter({ hasText: USERS.planner.name })).toContainText("planner");
    await expect(users.filter({ hasText: USERS.admin.name })).toContainText("admin");
    expect(await violations(page)).toEqual([]);
  });

  test("Settings (admin): a role changes and changes back, one audit row each; never the admin's own", async ({ page }) => {
    await signIn(page, "admin");
    await page.goto("/ui#/settings");
    const rowsBefore = Number(sql("SELECT count(*) FROM audit_log WHERE action = 'user.role_change'"));
    const select = page.getByLabel(`Change the role of ${USERS.controller.name}`);
    const save = page.locator("tr[data-user]", { hasText: USERS.controller.name }).getByRole("button", { name: "Save role" });
    await select.selectOption("planner");
    await save.click();
    await expect(page.getByText("Role saved")).toBeVisible();
    await expect(select).toHaveValue("planner");
    await select.selectOption("controller");
    await save.click();
    await expect(select).toHaveValue("controller");
    await expect.poll(() => Number(sql("SELECT count(*) FROM audit_log WHERE action = 'user.role_change'"))).toBe(rowsBefore + 2);
    await page.getByLabel(`Change the role of ${USERS.admin.name}`).selectOption("planner");
    await page.locator("tr[data-user]", { hasText: USERS.admin.name }).getByRole("button", { name: "Save role" }).click();
    await expect(page.getByText("You cannot change your own role.")).toBeVisible();
  });

  test("Settings (admin): the connections say they are not set up without the server key", async ({ page }) => {
    await signIn(page, "admin");
    await page.goto("/ui#/settings");
    const connections = page.getByTestId("connections");
    await expect(connections.getByTestId("not-configured")).toContainText("CONNECTIONS_KEY");
    await expect(connections.getByTestId("erp-status")).toHaveText("not set up");
    await expect(connections.getByTestId("gmail-card")).toContainText("gmail.readonly");
    await expect(connections.getByRole("button", { name: "Connect Gmail" })).toBeDisabled();
    // nothing reaches Google here: the button is off, and a save is refused without the key
    const save = await page.request.post("/api/ui/admin/connections/gmail", {
      data: { client_id: "x.apps.googleusercontent.com", redirect_uri: "", client_secret: "s" },
      headers: { Origin: new URL(page.url()).origin },
    });
    expect([save.status(), await save.json()]).toEqual([409, { error: "changed" }]);
  });

  test("a planner gets 403 on the settings data and a refusal on the screen", async ({ page }) => {
    await signIn(page, "planner");
    const connections = await page.request.get("/api/ui/admin/connections");
    expect(connections.status()).toBe(403);
    const denied = await page.request.get("/api/ui/admin/users");
    expect([denied.status(), await denied.json()]).toEqual([403, { error: "forbidden" }]);
    await page.goto("/ui#/settings");
    await expect(page.getByRole("alert")).toContainText("Your role may not do this.");
  });

  test("no console error or warning across the screens", async ({ page }) => {
    const problems: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error" || m.type() === "warning") problems.push(`${m.type()}: ${m.text().slice(0, 200)}`);
    });
    page.on("pageerror", (e) => problems.push(`pageerror: ${e.message.slice(0, 200)}`));
    await signIn(page, "admin");
    for (const hash of [`#/?as_of=${ANCHOR}`, `#/orders?as_of=${ANCHOR}`, `#/events/${EVENT}?as_of=${ANCHOR}`, `#/suppliers?as_of=${ANCHOR}`, `#/confirmations?as_of=${ANCHOR}`, `#/customers?as_of=${ANCHOR}`, "#/settings"]) {
      await page.goto(`/ui${hash}`);
      await page.waitForLoadState("networkidle");
    }
    expect([...new Set(problems)]).toEqual([]);
  });

  test("/api/ui/me gives the capabilities, never the user's email", async ({ page }) => {
    await signIn(page, "planner");
    const me = (await (await page.request.get("/api/ui/me")).json()) as { capabilities: string[]; name: string };
    expect(me.capabilities).toContain("act_on_events");
    expect((me as unknown as { screens: string[] }).screens).toEqual(["today", "orders", "event", "suppliers", "confirmations", "customers"]);
    expect(JSON.stringify(me)).not.toContain(USERS.planner.email);
  });
});

test.describe("Italian by default", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("the login and the app start in Italian; the toggle switches both", async ({ page }) => {
    await page.goto("/login");
    await expect(page.locator("html")).toHaveAttribute("lang", "it");
    await expect(page.getByRole("heading", { level: 1, name: "Accedi" })).toBeVisible();
    await page.getByLabel("Email").fill(USERS.planner.email);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Accedi" }).click();
    await expect(page.getByRole("navigation", { name: "Principale" })).toBeVisible();
    await page.goto(`/ui#/customers?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1, name: "Consegne clienti" })).toBeVisible();
    await page.getByRole("button", { name: "EN" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Customer deliveries" })).toBeVisible();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  });
});
