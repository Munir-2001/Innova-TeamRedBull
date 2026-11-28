import { expect, test, type Page } from "@playwright/test";

import { agent } from "./global-setup";
import { EN_COOKIE } from "./lang";
import { PASSWORD, USERS } from "./users";

/** Sign-in in Iadi's look, the landing on /ui, sign-out, the session-ended and forbidden pages. */
async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
}

test("unauthenticated visitors are sent to the login page, in the app's look", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fui(#.*)?$/);
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await expect(page.locator(".login-word")).toContainText("innova");
  await expect(page.locator(".login-butterfly")).toBeVisible(); // Iadi's glowing butterfly (inline SVG)
  await expect(page.getByText(/no password/i)).toHaveCount(0); // the real sign-in, not her demo's
});

test("wrong password shows an error and stays on login", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.planner.email, "definitely wrong");
  await expect(page.getByRole("alert").filter({ hasText: "Email or password is wrong" })).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("a planner lands on /ui with Today, Orders at risk and Customer deliveries, no Settings", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.planner.email);
  await expect(page).toHaveURL(/\/ui(#.*)?$/);
  await expect(page.getByRole("heading", { level: 1, name: /Welcome back/ })).toBeVisible();
  await expect(page.getByTestId("current-role")).toHaveText("planner");
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.locator("a b")).toHaveText(["Supplier follow-up", "Orders at risk", "Supplier analysis", "Confirmations", "Customer deliveries"]);
  // a signed-in visit to the login page goes back to the app
  await page.goto("/login");
  await expect(page).toHaveURL(/\/ui(#.*)?$/);
});

test("an admin sees Settings and signs out", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.admin.email);
  const nav = page.getByRole("navigation", { name: "Main" });
  await nav.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  // the redirect to /login can land before the browser drops the session cookie: poll
  await expect
    .poll(async () => (await page.request.get("/api/ui/me", { maxRedirects: 0 })).status())
    .toBe(401);
  await page.goto("/ui");
  await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fui(#.*)?$/);
});

test("login never returns to another origin", async ({ page }) => {
  await page.goto("/login?callbackUrl=https://evil.example/");
  await signIn(page, USERS.planner.email);
  await expect(page).toHaveURL(/localhost:3010\/ui(#.*)?$/);
});

test("deactivating a user ends their session on the next call, in the app's look", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.revoked.email);
  await expect(page.getByRole("heading", { level: 1, name: /Welcome back/ })).toBeVisible();

  agent([
    "python", "-c",
    "import sys; from sqlalchemy import text; from innova_agent.db import session_scope\n" +
      "with session_scope() as s: s.execute(text('UPDATE users SET is_active=false WHERE email=:e'), {'e': sys.argv[1]})",
    USERS.revoked.email,
  ]);

  await page.reload();
  await expect(page).toHaveURL(/\/login\?ended=1$/);
  await expect(page.getByRole("status")).toHaveText("Your session ended. Sign in again.");
  await page.goto("/ui");
  await expect(page).toHaveURL(/\/login/);
});

test("a path no role may open shows the forbidden page in the app's look", async ({ page, context }) => {
  await context.addCookies([EN_COOKIE]);
  await page.goto("/login");
  await signIn(page, USERS.planner.email);
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await page.goto("/no-such-screen");
  await expect(page).toHaveURL(/\/forbidden$/);
  await expect(page.getByRole("heading", { level: 1, name: "No access" })).toBeVisible();
  await expect(page.getByText(/cannot open that page/)).toBeVisible();
  await page.getByRole("link", { name: "Back to the app" }).click();
  await expect(page).toHaveURL(/\/ui(#.*)?$/);
});

test("API routes answer 401 instead of redirecting", async ({ request }) => {
  const response = await request.get("/api/anything", { maxRedirects: 0 });
  expect(response.status()).toBe(401);
});
