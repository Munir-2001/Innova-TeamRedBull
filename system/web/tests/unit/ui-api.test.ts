import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => {
  class AgentError extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  }
  class NotFoundError extends AgentError {}
  return {
    AgentError,
    NotFoundError,
    getApiUser: vi.fn(),
    getSimClock: vi.fn(),
    signOut: vi.fn(),
    api: {
      customerImpact: vi.fn(),
      eventAssistant: vi.fn(),
      sim: vi.fn(),
      setSimClock: vi.fn(),
      assignments: vi.fn(),
      setAssignments: vi.fn(),
      eventsMeta: vi.fn(),
      events: vi.fn(),
      event: vi.fn(),
      eventLinks: vi.fn(),
      eventDecisions: vi.fn(),
      eventDecide: vi.fn(),
      eventDraft: vi.fn(),
      eventDraftUse: vi.fn(),
      eventEmailText: vi.fn(),
      eventMrp: vi.fn(),
      setRole: vi.fn(),
      dayDecisions: vi.fn(),
      dayStatus: vi.fn(),
      suppliers: vi.fn(),
      confirmations: vi.fn(),
      confirmationReply: vi.fn(),
      confirmationReplyUse: vi.fn(),
      confirmationAction: vi.fn(),
    },
  };
});

vi.mock("@/lib/session", () => ({ getApiUser: mocks.getApiUser }));
vi.mock("@/auth", () => ({ signOut: mocks.signOut }));
vi.mock("@/lib/request-context", () => ({ getSimClock: mocks.getSimClock }));
vi.mock("@/lib/api/client", () => ({ AgentError: mocks.AgentError, NotFoundError: mocks.NotFoundError, api: mocks.api }));

import {
  DecisionBody,
  DraftUseBody,
  UI_ERRORS,
  UiError,
  decisionAgentBody,
  defaultAsOf,
  draftUseAgentBody,
  errorCode,
  getEvent,
  getEventDecisions,
  getEventDraft,
  getEventEmailText,
  getEventLinks,
  getEventMrp,
  getEvents,
  getAdminUsers,
  getConfirmationReply,
  getConfirmations,
  getCustomers,
  getDayDecisions,
  getDayStatus,
  getSuppliers,
  getMe,
  getSim,
  isConfirmationId,
  isJson,
  maxAsOf,
  postAdminAssignment,
  postAdminRole,
  postConfirmationAction,
  postConfirmationReplyUse,
  postEventAssistant,
  postEventDecision,
  postEventDraftUse,
  postSignOut,
  postSimClock,
  screensFor,
  sameOrigin,
  uiAsOf,
  uiRoute,
} from "@/lib/ui-api";

const BASE = "http://localhost:3000";
const DAY = "2025-06-16";
const KEY = "announced-22";
const PLANNER = { id: "7", name: "Test Planner", email: "planner@e2e.example", role: "planner", capabilities: ["act_on_events", "approve_drafts"], scoped: false };
const READER = { ...PLANNER, email: "reader@e2e.example", capabilities: ["export"] };
const META = { export_date: "2025-12-31", last_complete_day: "2025-12-30", synthetic: true };

function get(path: string, headers: Record<string, string> = {}): Request {
  return new Request(`${BASE}${path}`, { headers: { host: "localhost:3000", ...headers } });
}

function post(path: string, body: unknown, headers: Record<string, string> = {}): Request {
  return new Request(`${BASE}${path}`, {
    method: "POST",
    headers: { host: "localhost:3000", origin: BASE, "content-type": "application/json", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

const noParams = { params: Promise.resolve({}) };
const keyParams = (key = KEY) => ({ params: Promise.resolve({ key }) });

async function codeOf(response: Response): Promise<[number, unknown]> {
  return [response.status, ((await response.json()) as { error?: unknown }).error];
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.getApiUser.mockResolvedValue(PLANNER);
  mocks.getSimClock.mockResolvedValue(null);
  mocks.api.eventsMeta.mockResolvedValue(META);
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("uiAsOf: as_of is required, never defaults to today", () => {
  it.each([
    [null, "bad_as_of"],
    ["", "bad_as_of"],
    ["today", "bad_as_of"],
    ["2025-02-30", "bad_as_of"],
    ["2025-6-1", "bad_as_of"],
    ["2026-01-01", "after_data"],
  ])("%s -> %s", (raw, code) => {
    expect(() => uiAsOf(raw, "2025-12-31")).toThrowError(new UiError(code as "bad_as_of"));
  });

  it.each(["2025-12-31", "2025-01-01"])("%s passes", (raw) => {
    expect(uiAsOf(raw, "2025-12-31")).toBe(raw);
  });
});

describe("the default and the last day", () => {
  it.each([
    // today, export, last complete, sim day, last day with items -> default, max
    ["2026-11-20", "2025-12-31", "2025-12-30", undefined, undefined, "2025-12-30", "2025-12-31"],
    ["2026-11-20", "2025-12-31", undefined, undefined, undefined, "2025-12-31", "2025-12-31"],
    ["2025-06-16", "2025-12-31", "2025-12-30", undefined, undefined, "2025-06-16", "2025-06-16"],
    ["2026-11-20", "2025-12-31", "2025-12-30", "2025-03-04", undefined, "2025-03-04", "2025-03-04"],
    // the last complete day is empty: open on the last day with items
    ["2026-11-20", "2025-12-31", "2025-12-31", undefined, "2025-12-17", "2025-12-17", "2025-12-31"],
    ["2026-11-20", "2025-12-31", undefined, undefined, "2025-12-17", "2025-12-17", "2025-12-31"],
    // no day has items: the last complete day
    ["2026-11-20", "2025-12-31", "2025-12-30", undefined, null, "2025-12-30", "2025-12-31"],
    // never after the last complete day, never after today; the simulated day wins
    ["2026-11-20", "2025-12-31", "2025-12-30", undefined, "2025-12-31", "2025-12-30", "2025-12-31"],
    ["2025-06-16", "2025-12-31", "2025-12-30", undefined, "2025-12-17", "2025-06-16", "2025-06-16"],
    ["2026-11-20", "2025-12-31", "2025-12-30", "2025-03-04", "2025-12-17", "2025-03-04", "2025-03-04"],
  ])("today %s, export %s, complete %s, sim %s, item day %s -> %s (max %s)", (today, exportDate, complete, sim, itemDay, fallback, max) => {
    expect(defaultAsOf(today, exportDate, complete, sim, itemDay)).toBe(fallback);
    expect(maxAsOf(today, exportDate, sim)).toBe(max);
  });
});

describe("errorCode: a status becomes a code, never the agent's text", () => {
  it.each([
    [new mocks.AgentError("the lock message names a path", 503), "GET", "data_unavailable"],
    [new mocks.AgentError("x", 403), "GET", "forbidden"],
    [new mocks.NotFoundError("x", 404), "GET", "not_found"],
    [new mocks.AgentError("x", 409), "POST", "changed"],
    [new mocks.AgentError("x", 422), "GET", "after_data"],
    [new mocks.AgentError("x", 422), "POST", "refused"],
    [new mocks.AgentError("x", 401), "GET", "agent_error"],
    [new mocks.AgentError("x", 500), "GET", "agent_error"],
    [Object.assign(new Error("x"), { name: "TimeoutError" }), "GET", "timeout"],
    [Object.assign(new Error("x"), { name: "AbortError" }), "GET", "timeout"],
    [new UiError("bad_key"), "GET", "bad_key"],
    [new Error("schema drift"), "GET", "agent_error"],
    ["not an error", "GET", "agent_error"],
  ] as const)("%s on %s -> %s", (error, method, code) => {
    expect(errorCode(error, method)).toBe(code);
  });
});

describe("POST checks: Origin and content type", () => {
  it.each([
    [{ origin: BASE }, true],
    [{}, false],
    [{ origin: "https://evil.example" }, false],
    [{ origin: "null" }, false],
    [{ origin: "https://localhost:3000" }, false],
    [{ origin: "https://app.innova.example", "x-forwarded-host": "app.innova.example", "x-forwarded-proto": "https" }, true],
    [{ origin: "https://evil.example", "x-forwarded-host": "app.innova.example", "x-forwarded-proto": "https" }, false],
  ])("origin %j -> %s", (headers, expected) => {
    expect(sameOrigin(new Request(`${BASE}/api/ui/x`, { method: "POST", headers: { host: "localhost:3000", ...headers } }))).toBe(expected);
  });

  it("no Host header -> refused", () => {
    expect(sameOrigin(new Request(`${BASE}/api/ui/x`, { method: "POST", headers: { origin: BASE } }))).toBe(false);
  });

  it.each([
    ["application/json", true],
    ["application/json; charset=utf-8", true],
    ["application/x-www-form-urlencoded", false],
    ["text/plain", false],
    [undefined, false],
  ])("content type %s -> %s", (type, expected) => {
    expect(isJson(new Request(`${BASE}/api/ui/x`, { method: "POST", headers: type ? { "content-type": type } : {} }))).toBe(expected);
  });
});

describe("request bodies are strict and the actor is the session's", () => {
  it("builds the decision body field by field", () => {
    const body = DecisionBody.parse({ planner_action: "reject", event_key: "k1", reason: "  wrong line " });
    expect(decisionAgentBody(PLANNER, body)).toEqual({ planner_action: "reject", event_key: "k1", reason: "wrong line", actor: PLANNER.email });
  });

  it.each([
    [{ planner_action: "accept", event_key: "k1", actor: "someone@else.example" }],
    [{ planner_action: "accept", event_key: "k1", extra: 1 }],
    [{ planner_action: "send", event_key: "k1" }],
    [{ planner_action: "accept", event_key: "" }],
    [{ planner_action: "accept" }],
    [{ planner_action: "edit", event_key: "k1", reason: "x".repeat(501) }],
  ])("refuses %j", (raw) => {
    expect(DecisionBody.safeParse(raw).success).toBe(false);
  });

  it.each(["edit", "reject"] as const)("%s needs a reason", (action) => {
    expect(() => decisionAgentBody(PLANNER, DecisionBody.parse({ planner_action: action, event_key: "k1", reason: "  " }))).toThrowError(new UiError("bad_reason"));
  });

  it("accept needs none", () => {
    expect(decisionAgentBody(PLANNER, DecisionBody.parse({ planner_action: "accept", event_key: "k1" })).reason).toBe("");
  });

  it("the draft-use body has no text field and no client actor", () => {
    expect(DraftUseBody.safeParse({ kind: "draft_copied", language: "it", event_key: "k1", body: "text" }).success).toBe(false);
    expect(DraftUseBody.safeParse({ kind: "draft_copied", language: "it", event_key: "k1", actor: "a@b.example" }).success).toBe(false);
    expect(DraftUseBody.safeParse({ kind: "draft_sent", language: "it", event_key: "k1" }).success).toBe(false);
    expect(draftUseAgentBody(PLANNER, DraftUseBody.parse({ kind: "draft_opened", language: "en", event_key: "k1" }))).toEqual({
      kind: "draft_opened",
      language: "en",
      event_key: "k1",
      actor: PLANNER.email,
    });
  });
});

describe("uiRoute", () => {
  const events = uiRoute({ name: "events" }, getEvents);
  const decide = uiRoute<{ key: string }>({ name: "event-decision", method: "POST", capability: "act_on_events" }, postEventDecision);
  const draft = uiRoute<{ key: string }>({ name: "event-draft", capability: "act_on_events" }, getEventDraft);
  const draftUse = uiRoute<{ key: string }>({ name: "event-draft-use", method: "POST", capability: "act_on_events" }, postEventDraftUse);

  it("401 without an active user, before any agent call", async () => {
    mocks.getApiUser.mockResolvedValue(null);
    expect(await codeOf(await events(get(`/api/ui/events?as_of=${DAY}`), noParams))).toEqual([401, "unauthorized"]);
    expect(await codeOf(await decide(post(`/api/ui/events/${KEY}/decisions?as_of=${DAY}`, { planner_action: "accept", event_key: "k1" }), keyParams()))).toEqual([401, "unauthorized"]);
    for (const call of Object.values(mocks.api)) expect(call).not.toHaveBeenCalled();
  });

  it("answers with the data and no-store", async () => {
    mocks.api.events.mockResolvedValue({ items: [] });
    const response = await events(get(`/api/ui/events?as_of=${DAY}&mode=with_slip`), noParams);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({ items: [] });
    expect(mocks.api.events).toHaveBeenCalledWith(DAY, "with_slip", "all");
  });

  it.each([
    ["/api/ui/events", 400, "bad_as_of"],
    ["/api/ui/events?as_of=yesterday", 400, "bad_as_of"],
    ["/api/ui/events?as_of=2026-11-20", 422, "after_data"],
    [`/api/ui/events?as_of=${DAY}&mode=risk`, 400, "bad_param"],
  ])("%s -> %s %s, the engine is not asked", async (path, status, code) => {
    expect(await codeOf(await events(get(path), noParams))).toEqual([status, code]);
    expect(mocks.api.events).not.toHaveBeenCalled();
  });

  it("in simulation mode the last day is the simulated day", async () => {
    mocks.getSimClock.mockResolvedValue({ enabled: true, sim_id: "s1", start: "2025-03-01", end: "2025-03-31", day: "2025-03-04" });
    expect(await codeOf(await events(get("/api/ui/events?as_of=2025-03-05"), noParams))).toEqual([422, "after_data"]);
    mocks.api.events.mockResolvedValue({ items: [] });
    expect((await events(get("/api/ui/events?as_of=2025-03-04"), noParams)).status).toBe(200);
  });

  it("an agent failure leaves as a code: no message, no path", async () => {
    mocks.api.eventsMeta.mockRejectedValue(new mocks.AgentError("DATA_DIR /somewhere/real is locked", 503));
    const response = await events(get(`/api/ui/events?as_of=${DAY}`), noParams);
    expect(response.status).toBe(503);
    expect(await response.text()).toBe('{"error":"data_unavailable"}');
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(console.error).toHaveBeenCalledWith("ui-api events: data_unavailable");
  });

  it("an unknown failure is 502 agent_error, not a thrown 500", async () => {
    mocks.api.events.mockRejectedValue(new Error("parse"));
    expect(await codeOf(await events(get(`/api/ui/events?as_of=${DAY}`), noParams))).toEqual([502, "agent_error"]);
  });

  it("a failing user lookup is an error code too", async () => {
    mocks.getApiUser.mockRejectedValue(Object.assign(new Error("slow"), { name: "TimeoutError" }));
    expect(await codeOf(await events(get(`/api/ui/events?as_of=${DAY}`), noParams))).toEqual([504, "timeout"]);
  });

  it("a decision carries the session's actor and the validated fields only", async () => {
    mocks.api.eventDecide.mockResolvedValue({ entry_id: 1 });
    const response = await decide(post(`/api/ui/events/${KEY}/decisions?as_of=${DAY}`, { planner_action: "edit", event_key: "k1", reason: " partial first " }), keyParams());
    expect(response.status).toBe(200);
    expect(mocks.api.eventDecide).toHaveBeenCalledWith(DAY, KEY, "announced", { planner_action: "edit", event_key: "k1", reason: "partial first", actor: PLANNER.email });
  });

  it.each([
    ["a client actor", { planner_action: "accept", event_key: "k1", actor: "boss@innova.example" }, {}, 400, "bad_body"],
    ["no reason on reject", { planner_action: "reject", event_key: "k1" }, {}, 400, "bad_reason"],
    ["broken JSON", "{", {}, 400, "bad_body"],
    ["no Origin", { planner_action: "accept", event_key: "k1" }, { origin: "" }, 403, "forbidden"],
    ["a foreign Origin", { planner_action: "accept", event_key: "k1" }, { origin: "https://evil.example" }, 403, "forbidden"],
    ["a form content type", "planner_action=accept", { "content-type": "application/x-www-form-urlencoded" }, 403, "forbidden"],
  ])("a decision with %s is refused", async (_name, body, headers, status, code) => {
    const request = post(`/api/ui/events/${KEY}/decisions?as_of=${DAY}`, body, headers);
    if ("origin" in headers && headers.origin === "") request.headers.delete("origin");
    expect(await codeOf(await decide(request, keyParams()))).toEqual([status, code]);
    expect(mocks.api.eventDecide).not.toHaveBeenCalled();
  });

  it("a user without the capability gets 403 before the agent is asked", async () => {
    mocks.getApiUser.mockResolvedValue(READER);
    expect(await codeOf(await decide(post(`/api/ui/events/${KEY}/decisions?as_of=${DAY}`, { planner_action: "accept", event_key: "k1" }), keyParams()))).toEqual([403, "forbidden"]);
    expect(await codeOf(await draft(get(`/api/ui/events/${KEY}/draft?as_of=${DAY}`), keyParams()))).toEqual([403, "forbidden"]);
    for (const call of Object.values(mocks.api)) expect(call).not.toHaveBeenCalled();
  });

  it("a stale page gets 409 changed", async () => {
    mocks.api.eventDecide.mockRejectedValue(new mocks.AgentError("x", 409));
    expect(await codeOf(await decide(post(`/api/ui/events/${KEY}/decisions?as_of=${DAY}`, { planner_action: "accept", event_key: "k1" }), keyParams()))).toEqual([409, "changed"]);
  });

  it.each(["announced-22x", "22", "../meta", "predicted-"])("the key %s is refused", async (key) => {
    const detail = uiRoute<{ key: string }>({ name: "event" }, getEvent);
    expect(await codeOf(await detail(get(`/api/ui/events/x?as_of=${DAY}`), keyParams(key)))).toEqual([400, "bad_key"]);
    expect(mocks.api.event).not.toHaveBeenCalled();
  });

  it("detail, links and decisions pass the day, the key and the mode", async () => {
    mocks.api.event.mockResolvedValue({ key: KEY });
    mocks.api.eventLinks.mockResolvedValue({ items: [], total: 0 });
    mocks.api.eventDecisions.mockResolvedValue({ items: [] });
    await uiRoute<{ key: string }>({ name: "event" }, getEvent)(get(`/api/ui/events/${KEY}?as_of=${DAY}`), keyParams());
    await uiRoute<{ key: string }>({ name: "event-links" }, getEventLinks)(get(`/api/ui/events/${KEY}/links?as_of=${DAY}&mode=with_slip`), keyParams());
    await uiRoute<{ key: string }>({ name: "event-decisions" }, getEventDecisions)(get(`/api/ui/events/${KEY}/decisions?as_of=${DAY}`), keyParams());
    expect(mocks.api.event).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(mocks.api.eventLinks).toHaveBeenCalledWith(DAY, KEY, "with_slip");
    expect(mocks.api.eventDecisions).toHaveBeenCalledWith(DAY, KEY);
  });

  it("the draft language is the param, else the cookie, else Italian", async () => {
    mocks.api.eventDraft.mockResolvedValue({ drafted: true });
    await draft(get(`/api/ui/events/${KEY}/draft?as_of=${DAY}&lang=en`), keyParams());
    await draft(get(`/api/ui/events/${KEY}/draft?as_of=${DAY}`, { cookie: "a=b; innova_lang=en" }), keyParams());
    await draft(get(`/api/ui/events/${KEY}/draft?as_of=${DAY}`), keyParams());
    expect(mocks.api.eventDraft.mock.calls.map((c) => c[3])).toEqual(["en", "en", "it"]);
    expect(await codeOf(await draft(get(`/api/ui/events/${KEY}/draft?as_of=${DAY}&lang=de`), keyParams()))).toEqual([400, "bad_param"]);
  });

  it("a draft use is logged with the session's actor and no text", async () => {
    mocks.api.eventDraftUse.mockResolvedValue({ entry_id: 2, kind: "draft_copied" });
    const response = await draftUse(post(`/api/ui/events/${KEY}/draft-use?as_of=${DAY}`, { kind: "draft_copied", language: "it", event_key: "k1" }), keyParams());
    expect(response.status).toBe(200);
    expect(mocks.api.eventDraftUse).toHaveBeenCalledWith(DAY, KEY, "announced", { kind: "draft_copied", language: "it", event_key: "k1", actor: PLANNER.email });
    expect(await codeOf(await draftUse(post(`/api/ui/events/${KEY}/draft-use?as_of=${DAY}`, { kind: "draft_copied", language: "it", event_key: "k1", body: "the text" }), keyParams()))).toEqual([400, "bad_body"]);
  });
});

describe("/api/ui/me", () => {
  const me = uiRoute({ name: "me" }, getMe);

  it("gives the role, the language and the day to open on: the last complete day, not today", async () => {
    const response = await me(get("/api/ui/me", { cookie: "innova_lang=en" }), noParams);
    expect(await response.json()).toEqual({
      name: PLANNER.name,
      role: "planner",
      capabilities: PLANNER.capabilities,
      screens: ["today", "orders", "event", "suppliers", "confirmations"],
      can_move_clock: false,
      scoped: false,
      locale: "en",
      default_as_of: "2025-12-30",
      max_as_of: "2025-12-31",
      export_date: "2025-12-31",
      last_complete_day: "2025-12-30",
      synthetic: true,
      sim: null,
      show_email_text: false,
      mode: "replay",
      live: null,
      data_available: true,
    });
  });

  it("without a data package (fresh install) still opens: the user and screens, no days", async () => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.api.eventsMeta.mockRejectedValue(new mocks.AgentError("contract package unavailable", 503));
    const response = await me(get("/api/ui/me"), noParams);
    expect(response.status).toBe(200);
    const body = (await response.json()) as Record<string, unknown>;
    expect(body).toMatchObject({
      name: ADMIN.name,
      role: "admin",
      data_available: false,
      default_as_of: null,
      max_as_of: null,
      export_date: null,
      last_complete_day: null,
      sim: null,
      can_move_clock: false,
    });
    expect(body.screens).toContain("settings");
  });

  it("any other failure of the data is still an error", async () => {
    mocks.api.eventsMeta.mockRejectedValue(new mocks.AgentError("boom", 500));
    expect(await codeOf(await me(get("/api/ui/me"), noParams))).toEqual([502, "agent_error"]);
  });

  it("says whether the email text is on (the agent's flag)", async () => {
    mocks.api.eventsMeta.mockResolvedValue({ ...META, show_email_text: true });
    const body = (await (await me(get("/api/ui/me"), noParams)).json()) as Record<string, unknown>;
    expect(body.show_email_text).toBe(true);
  });

  it("opens on the agent's last day with items when the last complete day is empty", async () => {
    mocks.api.eventsMeta.mockResolvedValue({ ...META, last_complete_day: "2025-12-31", last_day_with_items: "2025-12-17" });
    const body = (await (await me(get("/api/ui/me"), noParams)).json()) as Record<string, unknown>;
    expect(body.default_as_of).toBe("2025-12-17");
    expect(body.last_complete_day).toBe("2025-12-31");
    expect(body.max_as_of).toBe("2025-12-31");
  });

  it("Italian without the cookie; the simulated day in simulation mode; no email in the body", async () => {
    mocks.getSimClock.mockResolvedValue({ enabled: true, sim_id: "s1", start: "2025-03-01", end: "2025-03-31", day: "2025-03-04" });
    const text = await (await me(get("/api/ui/me"), noParams)).text();
    const body = JSON.parse(text) as Record<string, unknown>;
    expect(body.locale).toBe("it");
    expect(body.default_as_of).toBe("2025-03-04");
    expect(body.max_as_of).toBe("2025-03-04");
    expect(body.sim).toEqual({ id: "s1", day: "2025-03-04" });
    expect(text).not.toContain(PLANNER.email);
  });
});

describe("every error code has a status", () => {
  it("statuses are 4xx or 5xx", () => {
    for (const status of Object.values(UI_ERRORS)) expect(status).toBeGreaterThanOrEqual(400);
  });
});

const SALES = { ...PLANNER, email: "sales@e2e.example", role: "sales", capabilities: ["export", "view_customers"] };
const ADMIN = { ...PLANNER, email: "admin@e2e.example", role: "admin", capabilities: ["act_on_events", "manage_users", "view_customers"] };
const SIM = { enabled: true, sim_id: "s1", start: "2025-03-01", end: "2025-03-31", day: "2025-03-04" };

describe("screens by role: enforced on the data routes, not only hidden", () => {
  it.each([
    ["sales", SALES, ["customers"]],
    ["sales without view_customers", { ...SALES, capabilities: [] }, []],
    ["planner", PLANNER, ["today", "orders", "event", "suppliers", "confirmations"]],
    ["buyer", { ...PLANNER, role: "buyer", capabilities: ["act_on_events", "view_customers"] }, ["today", "orders", "event", "suppliers", "confirmations", "customers"]],
    ["mrp_controller", { ...PLANNER, role: "mrp_controller", capabilities: ["act_on_events", "view_customers"] }, ["today", "orders", "event", "suppliers", "confirmations", "customers"]],
    ["legacy controller (read-only)", { ...PLANNER, role: "controller", capabilities: ["export", "view_customers"] }, ["today", "orders", "event", "suppliers", "confirmations", "customers"]],
    ["admin", ADMIN, ["today", "orders", "event", "suppliers", "confirmations", "customers", "settings"]],
  ] as const)("%s", (_name, user, want) => {
    expect(screensFor(user as Parameters<typeof screensFor>[0])).toEqual(want);
  });

  const events = uiRoute({ name: "events", screen: "today" }, getEvents);
  const event = uiRoute<{ key: string }>({ name: "event", screen: "event" }, getEvent);
  const customers = uiRoute({ name: "customers", capability: "view_customers", screen: "customers" }, getCustomers);
  const admin = uiRoute({ name: "admin-users", capability: "manage_users", screen: "settings" }, getAdminUsers);

  it("sales gets 403 on Today and the event, before the engine is asked, and reads the customers", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await events(get(`/api/ui/events?as_of=${DAY}`), noParams))).toEqual([403, "forbidden"]);
    expect(await codeOf(await event(get(`/api/ui/events/${KEY}?as_of=${DAY}`), keyParams()))).toEqual([403, "forbidden"]);
    expect(mocks.api.events).not.toHaveBeenCalled();
    expect(mocks.api.event).not.toHaveBeenCalled();
    mocks.api.customerImpact.mockResolvedValue({ total: 0, items: [] });
    expect((await customers(get(`/api/ui/customers?as_of=${DAY}&mode=with_slip`), noParams)).status).toBe(200);
    expect(mocks.api.customerImpact).toHaveBeenCalledWith(DAY, "with_slip");
  });

  it("customers need the day like every data call", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await customers(get("/api/ui/customers"), noParams))).toEqual([400, "bad_as_of"]);
    expect(await codeOf(await customers(get("/api/ui/customers?as_of=2026-11-20"), noParams))).toEqual([422, "after_data"]);
    expect(mocks.api.customerImpact).not.toHaveBeenCalled();
  });

  it("settings are for admins only", async () => {
    expect(await codeOf(await admin(get("/api/ui/admin/users"), noParams))).toEqual([403, "forbidden"]);
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.api.assignments.mockResolvedValue({ users: [] });
    expect((await admin(get("/api/ui/admin/users"), noParams)).status).toBe(200);
  });

  it("passes the live mode and the data's freshness through", async () => {
    const live = { updated_at: "2025-12-31T05:10:00+00:00", age_workdays: 3, stale_feeds: ["mrp_pegging"], stale: true };
    mocks.api.eventsMeta.mockResolvedValue({ ...META, mode: "live", live });
    const me = uiRoute({ name: "me" }, getMe);
    const body = (await (await me(get("/api/ui/me"), noParams)).json()) as Record<string, unknown>;
    expect(body.mode).toBe("live");
    expect(body.live).toEqual(live);
  });

  it("/api/ui/me lists the screens and whether the clock moves", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    const me = uiRoute({ name: "me" }, getMe);
    const body = (await (await me(get("/api/ui/me"), noParams)).json()) as Record<string, unknown>;
    expect(body.screens).toEqual(["customers"]);
    expect(body.can_move_clock).toBe(false);
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.getSimClock.mockResolvedValue(SIM);
    const admins = (await (await me(get("/api/ui/me"), noParams)).json()) as Record<string, unknown>;
    expect(admins.can_move_clock).toBe(true);
  });
});

describe("assistant", () => {
  const ask = uiRoute<{ key: string }>({ name: "event-assistant", method: "POST", screen: "event" }, postEventAssistant);
  const url = `/api/ui/events/${KEY}/assistant?as_of=${DAY}`;

  it("asks with the session's actor, the trimmed question and the cookie's language", async () => {
    mocks.api.eventAssistant.mockResolvedValue({ text: "ok" });
    const response = await ask(post(url, { question: "  why?  " }, { cookie: "innova_lang=en" }), keyParams());
    expect(response.status).toBe(200);
    expect(mocks.api.eventAssistant).toHaveBeenCalledWith(DAY, KEY, "announced", { question: "why?", lang: "en", actor: PLANNER.email });
  });

  it("passes a what-if as given, with the asked language", async () => {
    mocks.api.eventAssistant.mockResolvedValue({ text: "ok" });
    await ask(post(url, { question: "what if", what_if: { date: "2025-07-01", qty: 5 }, lang: "it" }), keyParams());
    expect(mocks.api.eventAssistant).toHaveBeenCalledWith(DAY, KEY, "announced", { question: "what if", what_if: { date: "2025-07-01", qty: 5 }, lang: "it", actor: PLANNER.email });
  });

  it.each([
    ["an empty question", { question: "   " }],
    ["a long question", { question: "x".repeat(501) }],
    ["a client actor", { question: "why", actor: "boss@innova.example" }],
    ["a bad what-if day", { question: "why", what_if: { date: "soon" } }],
    ["an extra what-if field", { question: "why", what_if: { date: "2025-07-01", note: "x" } }],
    ["another language", { question: "why", lang: "de" }],
  ])("%s is refused", async (_name, body) => {
    expect(await codeOf(await ask(post(url, body), keyParams()))).toEqual([400, "bad_body"]);
    expect(mocks.api.eventAssistant).not.toHaveBeenCalled();
  });

  it("sales may not ask (no event screen)", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await ask(post(url, { question: "why" }), keyParams()))).toEqual([403, "forbidden"]);
  });
});

describe("simulation", () => {
  const sim = uiRoute({ name: "sim" }, getSim);
  const clock = uiRoute({ name: "sim-clock", method: "POST" }, postSimClock);

  it("off: enabled false, without the clock", async () => {
    mocks.api.sim.mockResolvedValue({ enabled: false });
    expect(await (await sim(get("/api/ui/sim"), noParams)).json()).toEqual({ enabled: false });
  });

  it("on: the run with the clock's day", async () => {
    mocks.getSimClock.mockResolvedValue(SIM);
    mocks.api.sim.mockResolvedValue({ enabled: true, sim_id: "s1", start: "2025-03-01", end: "2025-03-31", days: [] });
    expect(await (await sim(get("/api/ui/sim"), noParams)).json()).toEqual({ enabled: true, sim_id: "s1", start: "2025-03-01", end: "2025-03-31", days: [], day: "2025-03-04" });
  });

  it("an admin moves the clock as themself", async () => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.getSimClock.mockResolvedValue(SIM);
    mocks.api.setSimClock.mockResolvedValue({ enabled: true, day: "2025-03-10" });
    expect((await clock(post("/api/ui/sim/clock", { day: "2025-03-10" }), noParams)).status).toBe(200);
    expect(mocks.api.setSimClock).toHaveBeenCalledWith("2025-03-10", ADMIN.email);
  });

  it.each([
    ["a planner", PLANNER, SIM, { day: "2025-03-10" }, 403, "forbidden"],
    ["a day outside the run", ADMIN, SIM, { day: "2025-04-01" }, 400, "bad_body"],
    ["a client actor", ADMIN, SIM, { day: "2025-03-10", actor: "x@y.example" }, 400, "bad_body"],
    ["simulation off", ADMIN, null, { day: "2025-03-10" }, 404, "not_found"],
  ])("%s is refused", async (_name, user, simClock, body, status, code) => {
    mocks.getApiUser.mockResolvedValue(user);
    mocks.getSimClock.mockResolvedValue(simClock);
    expect(await codeOf(await clock(post("/api/ui/sim/clock", body), noParams))).toEqual([status, code]);
    expect(mocks.api.setSimClock).not.toHaveBeenCalled();
  });
});

describe("admin assignments", () => {
  const assign = uiRoute<{ id: string }>({ name: "admin-assignment", method: "POST", capability: "manage_users", screen: "settings" }, postAdminAssignment);
  const idParams = (id: string) => ({ params: Promise.resolve({ id }) });

  it("replaces a user's suppliers and buyer codes, without duplicates", async () => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.api.setAssignments.mockResolvedValue({ id: 3 });
    const body = { suppliers: ["12345678", "12345678"], buyer_codes: ["AB1"] };
    expect((await assign(post("/api/ui/admin/users/3", body), idParams("3"))).status).toBe(200);
    expect(mocks.api.setAssignments).toHaveBeenCalledWith(3, { suppliers: ["12345678"], buyer_codes: ["AB1"] });
  });

  it.each([
    ["a malformed account", "3", { suppliers: ["1234"], buyer_codes: [] }, 400, "bad_body"],
    ["a bad user id", "x", { suppliers: [], buyer_codes: [] }, 400, "bad_param"],
    ["an extra field", "3", { suppliers: [], buyer_codes: [], role: "admin" }, 400, "bad_body"],
  ])("%s is refused", async (_name, id, body, status, code) => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    expect(await codeOf(await assign(post(`/api/ui/admin/users/${id}`, body), idParams(id)))).toEqual([status, code]);
    expect(mocks.api.setAssignments).not.toHaveBeenCalled();
  });

  it("a planner may not", async () => {
    expect(await codeOf(await assign(post("/api/ui/admin/users/3", { suppliers: [], buyer_codes: [] }), idParams("3")))).toEqual([403, "forbidden"]);
  });
});

describe("sign-out", () => {
  const out = uiRoute({ name: "sign-out", method: "POST" }, postSignOut);

  it("ends the session without a redirect, and needs our Origin", async () => {
    expect(await (await out(post("/api/ui/sign-out", {}), noParams)).json()).toEqual({ ok: true });
    expect(mocks.signOut).toHaveBeenCalledWith({ redirect: false });
    mocks.signOut.mockClear();
    expect(await codeOf(await out(post("/api/ui/sign-out", {}, { origin: "https://evil.example" }), noParams))).toEqual([403, "forbidden"]);
    expect(mocks.signOut).not.toHaveBeenCalled();
  });
});

describe("email text and the Cyberplan proposal on the event", () => {
  const text = uiRoute({ name: "event-email-text", screen: "event" }, getEventEmailText);
  const mrp = uiRoute({ name: "event-mrp", screen: "event" }, getEventMrp);

  it("pass the day, the key and the mode", async () => {
    mocks.api.eventEmailText.mockResolvedValue({ key: KEY, email_id: "1", body: "invented" });
    mocks.api.eventMrp.mockResolvedValue({ key: KEY, items: [] });
    expect((await text(get(`/api/ui/events/${KEY}/email-text?as_of=${DAY}`), keyParams())).status).toBe(200);
    expect((await mrp(get(`/api/ui/events/${KEY}/mrp?as_of=${DAY}&mode=with_slip`), keyParams())).status).toBe(200);
    expect(mocks.api.eventEmailText).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(mocks.api.eventMrp).toHaveBeenCalledWith(DAY, KEY, "with_slip");
  });

  it("the switch off (agent 404) is not_found; a bad key or no day never reaches the agent", async () => {
    mocks.api.eventEmailText.mockRejectedValue(new mocks.NotFoundError("x", 404));
    expect(await codeOf(await text(get(`/api/ui/events/${KEY}/email-text?as_of=${DAY}`), keyParams()))).toEqual([404, "not_found"]);
    mocks.api.eventEmailText.mockReset();
    expect(await codeOf(await text(get(`/api/ui/events/x/email-text?as_of=${DAY}`), keyParams("../x")))).toEqual([400, "bad_key"]);
    expect(await codeOf(await mrp(get(`/api/ui/events/${KEY}/mrp`), keyParams()))).toEqual([400, "bad_as_of"]);
    expect(mocks.api.eventEmailText).not.toHaveBeenCalled();
    expect(mocks.api.eventMrp).not.toHaveBeenCalled();
  });

  it("sales may not open the event screen's data", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await text(get(`/api/ui/events/${KEY}/email-text?as_of=${DAY}`), keyParams()))).toEqual([403, "forbidden"]);
    expect(await codeOf(await mrp(get(`/api/ui/events/${KEY}/mrp?as_of=${DAY}`), keyParams()))).toEqual([403, "forbidden"]);
  });
});

describe("Supplier follow-up tabs and Supplier analysis (24 Nov 2026)", () => {
  const decided = uiRoute({ name: "day-decisions", screen: "today" }, getDayDecisions);
  const suppliers = uiRoute({ name: "suppliers", screen: "suppliers" }, getSuppliers);

  it("pass the day (and the mode) to the agent", async () => {
    mocks.api.dayDecisions.mockResolvedValue({ as_of: DAY, items: [] });
    mocks.api.suppliers.mockResolvedValue({ as_of: DAY, total: 0, items: [] });
    expect((await decided(get(`/api/ui/day-decisions?as_of=${DAY}&mode=with_slip`), noParams)).status).toBe(200);
    expect((await suppliers(get(`/api/ui/suppliers?as_of=${DAY}`), noParams)).status).toBe(200);
    expect(mocks.api.dayDecisions).toHaveBeenCalledWith(DAY, "with_slip");
    expect(mocks.api.suppliers).toHaveBeenCalledWith(DAY);
  });

  it("need the day; sales opens neither", async () => {
    expect(await codeOf(await suppliers(get("/api/ui/suppliers"), noParams))).toEqual([400, "bad_as_of"]);
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await decided(get(`/api/ui/day-decisions?as_of=${DAY}`), noParams))).toEqual([403, "forbidden"]);
    expect(await codeOf(await suppliers(get(`/api/ui/suppliers?as_of=${DAY}`), noParams))).toEqual([403, "forbidden"]);
    expect(mocks.api.dayDecisions).not.toHaveBeenCalled();
    expect(mocks.api.suppliers).not.toHaveBeenCalled();
  });
});

describe("day status (#51: Computing this day…)", () => {
  const status = uiRoute({ name: "day-status" }, getDayStatus);

  it("passes the day and the mode; the answer is the agent's state", async () => {
    mocks.api.dayStatus.mockResolvedValue({ as_of: DAY, mode: "with_slip", state: "computing" });
    const response = await status(get(`/api/ui/day-status?as_of=${DAY}&mode=with_slip`), noParams);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ as_of: DAY, mode: "with_slip", state: "computing" });
    expect(mocks.api.dayStatus).toHaveBeenCalledWith(DAY, "with_slip");
  });

  it("needs a day the data holds and a known mode, before the agent is asked", async () => {
    expect(await codeOf(await status(get("/api/ui/day-status"), noParams))).toEqual([400, "bad_as_of"]);
    expect(await codeOf(await status(get(`/api/ui/day-status?as_of=2026-01-05`), noParams))).toEqual([422, "after_data"]);
    expect(await codeOf(await status(get(`/api/ui/day-status?as_of=${DAY}&mode=x`), noParams))).toEqual([400, "bad_param"]);
    expect(mocks.api.dayStatus).not.toHaveBeenCalled();
  });

  it("sales may ask too (Customer deliveries reads a day's run)", async () => {
    mocks.getApiUser.mockResolvedValue({ ...PLANNER, role: "sales", capabilities: ["view_customers"] });
    mocks.api.dayStatus.mockResolvedValue({ as_of: DAY, mode: "announced", state: "ready" });
    expect((await status(get(`/api/ui/day-status?as_of=${DAY}`), noParams)).status).toBe(200);
  });
});

describe("Confirmations list (#53)", () => {
  const confirmations = uiRoute({ name: "confirmations", screen: "confirmations" }, getConfirmations);

  it("passes the day to the agent and needs it", async () => {
    mocks.api.confirmations.mockResolvedValue({ as_of: DAY, available: true, check_version: "check-v1", counts: { mismatched: 0, matched: 0, to_check: 0 }, not_confirmation: 0, items: [] });
    expect((await confirmations(get(`/api/ui/confirmations?as_of=${DAY}`), noParams)).status).toBe(200);
    expect(mocks.api.confirmations).toHaveBeenCalledWith(DAY);
    expect(await codeOf(await confirmations(get("/api/ui/confirmations"), noParams))).toEqual([400, "bad_as_of"]);
  });

  it("is not a sales screen", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await confirmations(get(`/api/ui/confirmations?as_of=${DAY}`), noParams))).toEqual([403, "forbidden"]);
    expect(mocks.api.confirmations).not.toHaveBeenCalled();
  });
});

describe("confirmation reply (27 Nov 2026)", () => {
  const reply = uiRoute<{ id: string }>({ name: "confirmation-reply", capability: "act_on_events", screen: "confirmations" }, getConfirmationReply);
  const use = uiRoute<{ id: string }>({ name: "confirmation-reply-use", method: "POST", capability: "act_on_events", screen: "confirmations" }, postConfirmationReplyUse);
  const ID = "m-0123abcd:0";
  const idParams = (id = ID) => ({ params: Promise.resolve({ id }) });

  it.each([
    ["m-0123abcd:0", true],
    ["12345:-1", true],
    ["t-ab_c.d:12", true],
    ["m-1", false],
    ["m-1:x", false],
    ["../x:0", false],
    ["a b:0", false],
    [`${"a".repeat(81)}:0`, false],
  ])("id %s -> %s", (id, ok) => {
    expect(isConfirmationId(id)).toBe(ok);
  });

  it("asks the agent with the day and the language, else none (the supplier's)", async () => {
    mocks.api.confirmationReply.mockResolvedValue({});
    expect((await reply(get(`/api/ui/confirmations/${ID}/reply?as_of=${DAY}&lang=en`), idParams())).status).toBe(200);
    expect(mocks.api.confirmationReply).toHaveBeenLastCalledWith(DAY, ID, "en");
    expect((await reply(get(`/api/ui/confirmations/${ID}/reply?as_of=${DAY}`), idParams())).status).toBe(200);
    expect(mocks.api.confirmationReply).toHaveBeenLastCalledWith(DAY, ID, undefined);
  });

  it("refuses a bad id, a bad language, no day, a role without act_on_events", async () => {
    expect(await codeOf(await reply(get(`/api/ui/confirmations/x/reply?as_of=${DAY}`), idParams("x")))).toEqual([400, "bad_key"]);
    expect(await codeOf(await reply(get(`/api/ui/confirmations/${ID}/reply?as_of=${DAY}&lang=de`), idParams()))).toEqual([400, "bad_param"]);
    expect(await codeOf(await reply(get(`/api/ui/confirmations/${ID}/reply`), idParams()))).toEqual([400, "bad_as_of"]);
    mocks.getApiUser.mockResolvedValue(READER);
    expect(await codeOf(await reply(get(`/api/ui/confirmations/${ID}/reply?as_of=${DAY}`), idParams()))).toEqual([403, "forbidden"]);
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await use(post(`/api/ui/confirmations/${ID}/reply-use?as_of=${DAY}`, { kind: "reply_sent", language: "it" }), idParams()))).toEqual([403, "forbidden"]);
    expect(mocks.api.confirmationReply).not.toHaveBeenCalled();
    expect(mocks.api.confirmationReplyUse).not.toHaveBeenCalled();
  });

  it("logs the use with the signed-in user, never a client actor or the text", async () => {
    mocks.api.confirmationReplyUse.mockResolvedValue({ entry_id: 4, kind: "reply_sent" });
    const ok = await use(post(`/api/ui/confirmations/${ID}/reply-use?as_of=${DAY}`, { kind: "reply_sent", language: "it" }), idParams());
    expect(ok.status).toBe(200);
    expect(mocks.api.confirmationReplyUse).toHaveBeenCalledWith(DAY, ID, { kind: "reply_sent", language: "it", actor: PLANNER.email });
    for (const body of [
      { kind: "reply_sent", language: "it", actor: "x" },
      { kind: "reply_sent", language: "it", body: "the text" },
      { kind: "reply_mailed", language: "it" },
      { kind: "reply_sent", language: "de" },
    ]) {
      expect(await codeOf(await use(post(`/api/ui/confirmations/${ID}/reply-use?as_of=${DAY}`, body), idParams()))).toEqual([400, "bad_body"]);
    }
    expect(mocks.api.confirmationReplyUse).toHaveBeenCalledTimes(1);
  });
});

describe("confirmation actions: record / undo / ignore (30 Nov 2026)", () => {
  const ID = "m-0123abcd:0";
  const idParams = (id = ID) => ({ params: Promise.resolve({ id }) });
  const route = (action: "record" | "undo" | "ignore") =>
    uiRoute<{ id: string }>({ name: `confirmation-${action}`, method: "POST", capability: "act_on_events", screen: "confirmations" }, postConfirmationAction(action));

  it.each(["record", "undo", "ignore"] as const)("%s goes to the agent with the signed-in user as actor", async (action) => {
    mocks.api.confirmationAction.mockResolvedValue({ id: ID, action, changed: true, status: "confirmed_planner", recorded: null, entry_id: 3 });
    const ok = await route(action)(post(`/api/ui/confirmations/${ID}/${action}?as_of=${DAY}`, { reason: " seen the PDF " }), idParams());
    expect(ok.status).toBe(200);
    expect(mocks.api.confirmationAction).toHaveBeenLastCalledWith(DAY, ID, action, { actor: PLANNER.email, reason: "seen the PDF" });
    await route(action)(post(`/api/ui/confirmations/${ID}/${action}?as_of=${DAY}`, {}), idParams());
    expect(mocks.api.confirmationAction).toHaveBeenLastCalledWith(DAY, ID, action, { actor: PLANNER.email });
  });

  it("refuses a client actor, an unknown key, a bad id, no day, and a role without act_on_events", async () => {
    const record = route("record");
    for (const body of [{ actor: "x" }, { reason: "ok", values: [] }, { reason: "x".repeat(2001) }]) {
      expect(await codeOf(await record(post(`/api/ui/confirmations/${ID}/record?as_of=${DAY}`, body), idParams()))).toEqual([400, "bad_body"]);
    }
    expect(await codeOf(await record(post(`/api/ui/confirmations/x/record?as_of=${DAY}`, {}), idParams("x")))).toEqual([400, "bad_key"]);
    expect(await codeOf(await record(post(`/api/ui/confirmations/${ID}/record`, {}), idParams()))).toEqual([400, "bad_as_of"]);
    mocks.getApiUser.mockResolvedValue(READER);
    expect(await codeOf(await record(post(`/api/ui/confirmations/${ID}/record?as_of=${DAY}`, {}), idParams()))).toEqual([403, "forbidden"]);
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await route("undo")(post(`/api/ui/confirmations/${ID}/undo?as_of=${DAY}`, {}), idParams()))).toEqual([403, "forbidden"]);
    expect(mocks.api.confirmationAction).not.toHaveBeenCalled();
  });

  it("maps the agent's refusals to codes", async () => {
    const record = route("record");
    mocks.api.confirmationAction.mockRejectedValueOnce(new mocks.AgentError("refused", 422));
    expect(await codeOf(await record(post(`/api/ui/confirmations/${ID}/record?as_of=${DAY}`, {}), idParams()))).toEqual([422, "refused"]);
    mocks.api.confirmationAction.mockRejectedValueOnce(new mocks.AgentError("changed", 409));
    expect(await codeOf(await record(post(`/api/ui/confirmations/${ID}/record?as_of=${DAY}`, {}), idParams()))).toEqual([409, "changed"]);
  });
});

describe("admin role change", () => {
  const role = uiRoute<{ id: string }>({ name: "admin-role", method: "POST", capability: "manage_users", screen: "settings" }, postAdminRole);
  const idParams = (id: string) => ({ params: Promise.resolve({ id }) });

  it("sends the role only; the agent writes the audit row", async () => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.api.setRole.mockResolvedValue({ id: 3, role: "sales" });
    expect((await role(post("/api/ui/admin/users/3/role", { role: "sales" }), idParams("3"))).status).toBe(200);
    expect(mocks.api.setRole).toHaveBeenCalledWith(3, "sales");
  });

  it.each([
    ["an unknown role", "3", { role: "boss" }, 400, "bad_body"],
    ["an extra field", "3", { role: "sales", actor: "x@y.example" }, 400, "bad_body"],
    ["a bad user id", "x", { role: "sales" }, 400, "bad_param"],
  ])("%s is refused", async (_name, id, body, status, code) => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    expect(await codeOf(await role(post(`/api/ui/admin/users/${id}/role`, body), idParams(id)))).toEqual([status, code]);
    expect(mocks.api.setRole).not.toHaveBeenCalled();
  });

  it("the agent's 409 (own role) arrives as changed; a planner may not", async () => {
    mocks.getApiUser.mockResolvedValue(ADMIN);
    mocks.api.setRole.mockRejectedValue(new mocks.AgentError("x", 409));
    expect(await codeOf(await role(post("/api/ui/admin/users/7/role", { role: "buyer" }), idParams("7")))).toEqual([409, "changed"]);
    mocks.getApiUser.mockResolvedValue(PLANNER);
    expect(await codeOf(await role(post("/api/ui/admin/users/3/role", { role: "buyer" }), idParams("3")))).toEqual([403, "forbidden"]);
  });
});
