import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { publicRequest } from "@/lib/auth-public-url";

const CALLBACK = "/api/auth/callback/google?code=abc&state=xyz";

function req(
  listen: string,
  headers: Record<string, string>,
  init: { method?: string; body?: string } = {},
) {
  return new NextRequest(`${listen}${CALLBACK}`, { ...init, headers });
}

afterEach(() => vi.unstubAllEnvs());

describe("publicRequest", () => {
  it.each([
    ["Docker on the Mac", "http://0.0.0.0:3000", { host: "localhost:3100" }, "http://localhost:3100"],
    ["server, browser on the server", "http://127.0.0.1:3000", { host: "localhost:3000" }, "http://localhost:3000"],
    [
      "server behind IIS",
      "http://127.0.0.1:3000",
      { host: "127.0.0.1:3000", "x-forwarded-host": "followup.example.com", "x-forwarded-proto": "https" },
      "https://followup.example.com",
    ],
  ])("%s: the URL is the one the browser used", (_case, listen, headers, origin) => {
    const out = publicRequest(req(listen, headers));
    expect(out.nextUrl.origin).toBe(origin);
    expect(`${out.nextUrl.pathname}${out.nextUrl.search}`).toBe(CALLBACK);
  });

  it("AUTH_URL set: the request is left alone (Auth.js applies AUTH_URL itself)", () => {
    vi.stubEnv("AUTH_URL", "https://followup.example.com");
    const r = req("http://0.0.0.0:3000", { host: "localhost:3100" });
    expect(publicRequest(r)).toBe(r);
  });

  it("an odd forwarded protocol is ignored", () => {
    const r = req("http://0.0.0.0:3000", { host: "localhost:3100", "x-forwarded-proto": "javascript" });
    expect(publicRequest(r)).toBe(r);
  });

  it("keeps the method, headers and body of a POST", async () => {
    const out = publicRequest(
      req("http://0.0.0.0:3000", { host: "localhost:3100", cookie: "a=1" }, { method: "POST", body: "x=1" }),
    );
    expect(out.method).toBe("POST");
    expect(out.headers.get("cookie")).toBe("a=1");
    expect(await out.text()).toBe("x=1");
  });
});
