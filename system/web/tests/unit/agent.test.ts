import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fetchActiveUser, verifyCredentials, verifyGoogleUser } from "@/lib/agent";

const USER = { id: 3, email: "p@innova.example", display_name: "P", role: "planner", capabilities: ["act_on_events", "export"], scoped: false };

function mockFetch(status: number, body: unknown = {}) {
  const fn = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("verifyCredentials", () => {
  beforeEach(() => {
    vi.stubEnv("AGENT_API_URL", "http://agent:8000/");
    vi.stubEnv("INTERNAL_API_TOKEN", "tok");
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("posts credentials with the internal token and returns the user", async () => {
    const fetchFn = mockFetch(200, USER);
    await expect(verifyCredentials({ email: " p@innova.example ", password: "x" })).resolves.toEqual(USER);
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toBe("http://agent:8000/auth/verify");
    expect(init.headers["X-Internal-Token"]).toBe("tok");
    expect(JSON.parse(init.body)).toEqual({ email: "p@innova.example", password: "x" });
  });

  it.each([401, 422, 429])("returns null on %s", async (status) => {
    mockFetch(status);
    await expect(verifyCredentials({ email: "p@innova.example", password: "x" })).resolves.toBeNull();
  });

  it("rejects malformed input without calling the agent", async () => {
    const fetchFn = mockFetch(200, USER);
    await expect(verifyCredentials({ email: "", password: "" })).resolves.toBeNull();
    await expect(verifyCredentials(null)).resolves.toBeNull();
    expect(fetchFn).not.toHaveBeenCalled();
  });

  it("throws on server errors and on unexpected payloads", async () => {
    mockFetch(500);
    await expect(verifyCredentials({ email: "p@innova.example", password: "x" })).rejects.toThrow("500");
    mockFetch(200, { ...USER, role: "root" });
    await expect(verifyCredentials({ email: "p@innova.example", password: "x" })).rejects.toThrow();
  });

  it("throws when not configured", async () => {
    vi.stubEnv("INTERNAL_API_TOKEN", "");
    await expect(verifyCredentials({ email: "p@innova.example", password: "x" })).rejects.toThrow(
      "must be set",
    );
  });
});

describe("fetchActiveUser", () => {
  beforeEach(() => {
    vi.stubEnv("AGENT_API_URL", "http://agent:8000");
    vi.stubEnv("INTERNAL_API_TOKEN", "tok");
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("keeps the v2 roles and drops capabilities it does not know", async () => {
    mockFetch(200, { ...USER, role: "sales", capabilities: ["export", "fly"], scoped: true });
    await expect(fetchActiveUser("3")).resolves.toEqual({ ...USER, role: "sales", capabilities: ["export"], scoped: true });
  });

  it("returns the fresh user record", async () => {
    const fetchFn = mockFetch(200, USER);
    await expect(fetchActiveUser("3")).resolves.toEqual(USER);
    expect(fetchFn.mock.calls[0][0]).toBe("http://agent:8000/auth/users/3");
  });

  it("returns null for deactivated users and bad ids", async () => {
    const fetchFn = mockFetch(404);
    await expect(fetchActiveUser("3")).resolves.toBeNull();
    await expect(fetchActiveUser("../health")).resolves.toBeNull();
    expect(fetchFn).toHaveBeenCalledTimes(1);
  });

  it("throws when the agent fails", async () => {
    mockFetch(503);
    await expect(fetchActiveUser("3")).rejects.toThrow("503");
  });
});

describe("verifyGoogleUser", () => {
  beforeEach(() => {
    vi.stubEnv("AGENT_API_URL", "http://agent:8000/");
    vi.stubEnv("INTERNAL_API_TOKEN", "tok");
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("posts only the email, with the internal token", async () => {
    const fetchFn = mockFetch(200, USER);
    await expect(verifyGoogleUser(" p@innova.example ")).resolves.toEqual(USER);
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toBe("http://agent:8000/auth/verify-google-user");
    expect(init.headers["X-Internal-Token"]).toBe("tok");
    expect(JSON.parse(init.body)).toEqual({ email: "p@innova.example" });
  });

  it.each([401, 422])("returns null on %s (no such active account)", async (status) => {
    mockFetch(status);
    await expect(verifyGoogleUser("p@innova.example")).resolves.toBeNull();
  });

  it("throws when the agent fails", async () => {
    mockFetch(500);
    await expect(verifyGoogleUser("p@innova.example")).rejects.toThrow("500");
  });
});
