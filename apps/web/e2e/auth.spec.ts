import { expect, test, type Page } from "@playwright/test";

import { agent } from "./global-setup";
import { EN_COOKIE } from "./lang";
import { PASSWORD, USERS } from "./users";

async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("unauthenticated visitors are sent to the login page", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login\?callbackUrl=%2F$/);
  await expect(page.getByText("Supplier follow-up", { exact: true })).toBeVisible();
});

test("wrong password shows an error and stays on login", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.planner.email, "definitely wrong");
  await expect(page.getByRole("alert").filter({ hasText: "Email or password is wrong" })).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("planner signs in, sees the shell without Settings, and is blocked from it", async ({ page }) => {
  await page.goto("/");
  await signIn(page, USERS.planner.email);
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "Today" })).toBeVisible();
  await expect(page.getByTestId("current-user")).toHaveText(USERS.planner.name);
  await expect(page.getByTestId("current-role")).toHaveText("planner");
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link")).toHaveText([
    /^Today/,
    /^Orders at risk/,
    /^Customer deliveries/,
    /^Follow-ups/,
    /^Inbox/,
    /^Suppliers/,
  ]);
  await nav.getByRole("link", { name: "Suppliers" }).click();
  await expect(page.getByRole("heading", { name: "Suppliers" })).toBeVisible();

  await page.goto("/settings");
  await expect(page).toHaveURL(/\/forbidden$/);
  await expect(page.getByText(/cannot open that page/)).toBeVisible();
});

test("admin sees Settings and can sign out", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.admin.email);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/orders");
  await expect(page).toHaveURL(/\/login\?callbackUrl=%2Forders$/);
});

test("login returns to the requested page but never to another origin", async ({ page }) => {
  await page.goto("/suppliers");
  await signIn(page, USERS.planner.email);
  await expect(page).toHaveURL(/\/suppliers$/);

  await page.context().clearCookies();
  await page.context().addCookies([EN_COOKIE]); // keep the English UI the assertions read
  await page.goto("/login?callbackUrl=https://evil.example/");
  await signIn(page, USERS.planner.email);
  await expect(page).toHaveURL(/localhost:3010\/$/);
});

test("deactivating a user ends their session on the next page load", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, USERS.revoked.email);
  await expect(page.getByRole("heading", { name: "Today" })).toBeVisible();

  agent([
    "python", "-c",
    "import sys; from sqlalchemy import text; from innova_agent.db import session_scope\n" +
      "with session_scope() as s: s.execute(text('UPDATE users SET is_active=false WHERE email=:e'), {'e': sys.argv[1]})",
    USERS.revoked.email,
  ]);

  await page.goto("/orders");
  await expect(page).toHaveURL(/\/login\?ended=1$/);
  await expect(page.getByText("Your session ended")).toBeVisible();
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
});

test("API routes answer 401 instead of redirecting", async ({ request }) => {
  const response = await request.get("/api/anything", { maxRedirects: 0 });
  expect(response.status()).toBe(401);
});
