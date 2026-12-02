import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n/server", () => ({ getT: async () => (key: string) => key, getLocale: async () => "en" }));
vi.mock("@/app/login/actions", () => ({ login: vi.fn(), loginWithGoogle: vi.fn() }));

import LoginPage from "@/app/login/page";

async function render(params: Record<string, string> = {}) {
  const page = await LoginPage({ searchParams: Promise.resolve(params), params: Promise.resolve({}) } as never);
  return renderToStaticMarkup(page);
}

describe("login page: Sign in with Google", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("shows no Google button when it is not configured", async () => {
    vi.stubEnv("AUTH_GOOGLE_ID", "");
    vi.stubEnv("AUTH_GOOGLE_SECRET", "");
    const html = await render();
    expect(html).not.toContain("login.google");
    expect(html).toContain('name="password"'); // the password form is always there
  });

  it("shows the button when configured, and never the secret", async () => {
    vi.stubEnv("AUTH_GOOGLE_ID", "client-id.apps.example");
    vi.stubEnv("AUTH_GOOGLE_SECRET", "very-secret-value");
    const html = await render({ callbackUrl: "/ui" });
    expect(html).toContain("login.google");
    expect(html).toContain('name="password"');
    expect(html).not.toContain("very-secret-value");
    expect(html).not.toContain("client-id.apps.example");
  });

  it.each([
    ["AccessDenied", "login.googleRefused"],
    ["Configuration", "login.unavailable"],
  ])("a refused Google sign-in (%s) says it generically", async (error, message) => {
    const html = await render({ error });
    expect(html).toContain(message);
    expect(html).not.toContain(error);
  });
});
