import { beforeEach, describe, expect, it, vi } from "vitest";

/** Connections (admin): the JSON routes and Google's redirect back, with the agent and the cookie jar mocked. */
const mocks = vi.hoisted(() => {
  class AgentError extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  }
  const jar = new Map<string, { value: string; options?: Record<string, unknown> }>();
  return {
    AgentError,
    jar,
    getApiUser: vi.fn(),
    api: {
      connections: vi.fn(),
      saveErp: vi.fn(),
      testErp: vi.fn(),
      exportErp: vi.fn(),
      saveGmail: vi.fn(),
      startGmail: vi.fn(),
      gmailCallback: vi.fn(),
      disconnectGmail: vi.fn(),
    },
    cookies: {
      get: (name: string) => (jar.has(name) ? { name, value: jar.get(name)!.value } : undefined),
      set: (name: string, value: string, options?: Record<string, unknown>) => jar.set(name, { value, options }),
      delete: (arg: string | { name: string }) => jar.delete(typeof arg === "string" ? arg : arg.name),
    },
  };
});

vi.mock("@/lib/session", () => ({ getApiUser: mocks.getApiUser }));
vi.mock("@/auth", () => ({ signOut: vi.fn() }));
vi.mock("@/lib/request-context", () => ({ getSimClock: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ AgentError: mocks.AgentError, NotFoundError: mocks.AgentError, api: mocks.api }));
vi.mock("next/headers", () => ({ cookies: async () => mocks.cookies }));

import { gmailCallback, sameState, settingsUrl } from "@/lib/connections";
import { ErpBody, GMAIL_CALLBACK_PATH, GMAIL_STATE_COOKIE, getConnections, postErp, postErpExport, postErpTest, postGmail, postGmailDisconnect, postGmailStart, uiRoute } from "@/lib/ui-api";

const BASE = "http://localhost:3000";
const ADMIN = { id: "1", name: "Admin", email: "admin@e2e.example", role: "admin", capabilities: ["manage_users"], scoped: false };
const PLANNER = { ...ADMIN, role: "planner", capabilities: ["act_on_events"] };
const STATE = "s".repeat(43);
const noParams = { params: Promise.resolve({}) };

const ERP = {
  engine: "mssql",
  host: "erp.example.test",
  port: 1433,
  database: "erpdb",
  username: "readonly",
  tls: true,
  readonly_login: true,
  output_dir: "erp",
  schedule: { enabled: true, hourly_from: "07:00", hourly_to: "19:00", daily_at: "02:00:00" },
};

function post(path: string, body: unknown, headers: Record<string, string> = {}): Request {
  return new Request(`${BASE}${path}`, {
    method: "POST",
    headers: { host: "localhost:3000", origin: BASE, "content-type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
}

async function codeOf(response: Response): Promise<[number, unknown]> {
  return [response.status, ((await response.json()) as { error?: unknown }).error];
}

const routes = {
  get: uiRoute({ name: "admin-connections", capability: "manage_users", screen: "settings" }, getConnections),
  erp: uiRoute({ name: "admin-erp-save", method: "POST", capability: "manage_users", screen: "settings" }, postErp),
  test: uiRoute({ name: "admin-erp-test", method: "POST", capability: "manage_users", screen: "settings" }, postErpTest),
  export: uiRoute({ name: "admin-erp-export", method: "POST", capability: "manage_users", screen: "settings" }, postErpExport),
  gmail: uiRoute({ name: "admin-gmail-save", method: "POST", capability: "manage_users", screen: "settings" }, postGmail),
  start: uiRoute({ name: "admin-gmail-start", method: "POST", capability: "manage_users", screen: "settings" }, postGmailStart),
  disconnect: uiRoute({ name: "admin-gmail-disconnect", method: "POST", capability: "manage_users", screen: "settings" }, postGmailDisconnect),
};

beforeEach(() => {
  vi.resetAllMocks();
  mocks.jar.clear();
  mocks.getApiUser.mockResolvedValue(ADMIN);
});

describe("connections routes", () => {
  it("are for admins only, before the agent is asked", async () => {
    mocks.getApiUser.mockResolvedValue(PLANNER);
    expect(await codeOf(await routes.get(new Request(`${BASE}/api/ui/admin/connections`), noParams))).toEqual([403, "forbidden"]);
    expect(await codeOf(await routes.erp(post("/x", ERP), noParams))).toEqual([403, "forbidden"]);
    expect(await codeOf(await routes.start(post("/x", {}), noParams))).toEqual([403, "forbidden"]);
    expect(mocks.api.connections).not.toHaveBeenCalled();
    expect(mocks.api.startGmail).not.toHaveBeenCalled();
  });

  it("a POST from another site is refused", async () => {
    expect(await codeOf(await routes.test(post("/x", {}, { origin: "https://evil.example" }), noParams))).toEqual([403, "forbidden"]);
    expect(mocks.api.testErp).not.toHaveBeenCalled();
  });

  it("an empty password keeps the saved one; a typed one is passed through once", async () => {
    mocks.api.saveErp.mockResolvedValue({});
    await routes.erp(post("/x", { ...ERP, password: "" }), noParams);
    expect(mocks.api.saveErp).toHaveBeenLastCalledWith(ERP);
    await routes.erp(post("/x", { ...ERP, password: "pw-typed" }), noParams);
    expect(mocks.api.saveErp).toHaveBeenLastCalledWith({ ...ERP, password: "pw-typed" });
  });

  it.each([
    ["an unknown key", { ...ERP, url: "mssql://x" }],
    ["a bad time", { ...ERP, schedule: { ...ERP.schedule, daily_at: "25:00" } }],
    ["a port out of range", { ...ERP, port: 70000 }],
    ["another engine", { ...ERP, engine: "oracle" }],
  ])("%s is refused", async (_name, body) => {
    expect(await codeOf(await routes.erp(post("/x", body), noParams))).toEqual([400, "bad_body"]);
    expect(mocks.api.saveErp).not.toHaveBeenCalled();
    expect(ErpBody.safeParse(body).success).toBe(false);
  });

  it("export busy and agent refusals become codes, never the agent's text", async () => {
    mocks.api.exportErp.mockRejectedValue(new mocks.AgentError("agent said: busy", 409));
    expect(await codeOf(await routes.export(post("/x", {}), noParams))).toEqual([409, "changed"]);
    mocks.api.testErp.mockResolvedValue({ ok: false, error_class: "timeout", tested_at: null });
    expect(await (await routes.test(post("/x", {}), noParams)).json()).toEqual({ ok: false, error_class: "timeout", tested_at: null });
  });

  it("the Gmail secret is write-only like the ERP password", async () => {
    mocks.api.saveGmail.mockResolvedValue({});
    const body = { client_id: "id.apps.googleusercontent.com", redirect_uri: `${BASE}${GMAIL_CALLBACK_PATH}` };
    await routes.gmail(post("/x", { ...body, client_secret: "" }), noParams);
    expect(mocks.api.saveGmail).toHaveBeenLastCalledWith(body);
    await routes.gmail(post("/x", { ...body, client_secret: "cs" }), noParams);
    expect(mocks.api.saveGmail).toHaveBeenLastCalledWith({ ...body, client_secret: "cs" });
    mocks.api.disconnectGmail.mockResolvedValue({ connected: false });
    expect((await routes.disconnect(post("/x", {}), noParams)).status).toBe(200);
  });

  it("starting the consent keeps the state in an http-only cookie and gives the browser only the URL", async () => {
    mocks.api.startGmail.mockResolvedValue({ auth_url: "https://accounts.google.com/o/oauth2/v2/auth?x=1", state: STATE });
    const answer = await routes.start(post("/x", {}), noParams);
    expect(await answer.json()).toEqual({ auth_url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" });
    const cookie = mocks.jar.get(GMAIL_STATE_COOKIE);
    expect(cookie?.value).toBe(STATE);
    expect(cookie?.options).toMatchObject({ httpOnly: true, sameSite: "lax", path: GMAIL_CALLBACK_PATH, secure: false, maxAge: 600 });
    mocks.jar.clear();
    await routes.start(post("/x", {}, { "x-forwarded-proto": "https", origin: "https://localhost:3000" }), noParams);
    expect(mocks.jar.get(GMAIL_STATE_COOKIE)?.options).toMatchObject({ secure: true });
  });
});

describe("Google's redirect back", () => {
  const back = (query: string) => new Request(`${BASE}${GMAIL_CALLBACK_PATH}?${query}`, { headers: { host: "localhost:3000" } });
  const target = (response: Response) => response.headers.get("location");

  it("connects when the state matches this browser's cookie, and drops the cookie", async () => {
    mocks.jar.set(GMAIL_STATE_COOKIE, { value: STATE });
    mocks.api.gmailCallback.mockResolvedValue({ connected: true });
    const response = await gmailCallback(back(`state=${STATE}&code=c-1`));
    expect(response.status).toBe(303);
    expect(target(response)).toBe(`${BASE}/ui#/settings?gmail=connected`);
    expect(mocks.api.gmailCallback).toHaveBeenCalledWith({ state: STATE, code: "c-1" });
    expect(mocks.jar.has(GMAIL_STATE_COOKIE)).toBe(false);
  });

  it.each([
    ["no cookie", null, `state=${STATE}&code=c`, "state"],
    ["another state", "t".repeat(43), `state=${STATE}&code=c`, "state"],
    ["no code", STATE, `state=${STATE}`, "state"],
    ["denied at Google", STATE, "error=access_denied", "denied"],
  ])("%s: never asks the agent", async (_name, cookie, query, result) => {
    if (cookie) mocks.jar.set(GMAIL_STATE_COOKIE, { value: cookie });
    const response = await gmailCallback(back(query));
    expect(target(response)).toBe(settingsUrl(back(query), result as "state").toString());
    expect(mocks.api.gmailCallback).not.toHaveBeenCalled();
  });

  it("an agent refusal ends on Settings with error; a non-admin with forbidden; no session at the login", async () => {
    mocks.jar.set(GMAIL_STATE_COOKIE, { value: STATE });
    mocks.api.gmailCallback.mockRejectedValue(new mocks.AgentError("x", 422));
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(target(await gmailCallback(back(`state=${STATE}&code=c`)))).toContain("gmail=error");
    mocks.getApiUser.mockResolvedValue(PLANNER);
    expect(target(await gmailCallback(back(`state=${STATE}&code=c`)))).toContain("gmail=forbidden");
    mocks.getApiUser.mockResolvedValue(null);
    expect(target(await gmailCallback(back(`state=${STATE}&code=c`)))).toBe(`${BASE}/login`);
  });

  it("compares states in constant time and only when both are there", () => {
    expect(sameState("abc", "abc")).toBe(true);
    expect(sameState("abc", "abd")).toBe(false);
    expect(sameState("abc", "abcd")).toBe(false);
    expect(sameState(undefined, "abc")).toBe(false);
  });
});
