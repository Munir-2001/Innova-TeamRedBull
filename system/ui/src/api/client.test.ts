import { describe, expect, it, vi } from "vitest";

import { DAY, makeCard, makeDecided, makeEvents, makeSupplierRow } from "../test/fixtures";
import { ApiError, DAY_POLL_MS, DAY_WAIT_MS, api, computingDay, errorOf, getRisk, listCases, listSuppliers } from "./client";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function stubFetch(response: Response | Error) {
  const mock = vi.fn(async (...args: [string, RequestInit]) => {
    void args;
    if (response instanceof Error) throw response;
    return response.clone();
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

describe("errorOf: a failed response becomes a code", () => {
  it.each([
    [401, { error: "unauthorized" }, "unauthorized"],
    [403, { error: "forbidden" }, "forbidden"],
    [404, { error: "not_found" }, "not_found"],
    [409, { error: "changed" }, "changed"],
    [422, { error: "after_data" }, "after_data"],
    [422, { error: "refused" }, "refused"],
    [400, { error: "bad_as_of" }, "bad_as_of"],
    [400, { error: "bad_reason" }, "bad_reason"],
    [503, { error: "data_unavailable" }, "data_unavailable"],
    [504, { error: "timeout" }, "timeout"],
    [502, { error: "agent_error" }, "agent_error"],
    // an unknown code or no JSON: the status decides, a server text is never shown
    [503, { error: "DATA_DIR /somewhere is locked" }, "data_unavailable"],
    [500, { detail: "trace" }, "agent_error"],
    [404, null, "not_found"],
  ])("%s %j -> %s", async (status, body, code) => {
    const error = await errorOf(jsonResponse(status, body));
    expect(error.code).toBe(code);
    expect(error.status).toBe(status);
  });

  it("an HTML error page is read by its status", async () => {
    expect((await errorOf(new Response("<html>", { status: 503 }))).code).toBe("data_unavailable");
  });
});

describe("the client", () => {
  it("every data call carries the day and goes to /api/ui on this origin", async () => {
    const fetchMock = stubFetch(jsonResponse(200, { items: [] }));
    await api.events("2025-06-16", "announced");
    await api.event("2025-06-16", "announced-22", "with_slip");
    await api.links("2025-06-16", "announced-22", "announced");
    await api.decisions("2025-06-16", "announced-22");
    await api.draft("2025-06-16", "announced-22", "announced", "it");
    const urls = fetchMock.mock.calls.map((c) => c[0]);
    expect(urls).toEqual([
      // a call on the day's engine run asks first whether the day is computed (#51)
      "/api/ui/day-status?as_of=2025-06-16&mode=announced",
      "/api/ui/events?as_of=2025-06-16&mode=announced",
      "/api/ui/day-status?as_of=2025-06-16&mode=with_slip",
      "/api/ui/events/announced-22?as_of=2025-06-16&mode=with_slip",
      "/api/ui/day-status?as_of=2025-06-16&mode=announced",
      "/api/ui/events/announced-22/links?as_of=2025-06-16&mode=announced",
      "/api/ui/events/announced-22/decisions?as_of=2025-06-16",
      "/api/ui/events/announced-22/draft?as_of=2025-06-16&mode=announced&lang=it",
    ]);
    for (const call of fetchMock.mock.calls) {
      expect(call[1].credentials).toBe("same-origin");
      expect(call[1].cache).toBe("no-store");
    }
  });

  it("a decision is JSON without an actor; a draft use has no text", async () => {
    const fetchMock = stubFetch(jsonResponse(200, { entry_id: 1 }));
    await api.decide("2025-06-16", "announced-22", "announced", { planner_action: "reject", event_key: "ek-22", reason: "wrong line" });
    await api.draftUse("2025-06-16", "announced-22", "announced", { kind: "draft_copied", language: "it", event_key: "ek-22" });
    const [decision, use] = fetchMock.mock.calls.map((c) => c[1]);
    expect(decision.method).toBe("POST");
    expect((decision.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    expect(JSON.parse(decision.body as string)).toEqual({ planner_action: "reject", event_key: "ek-22", reason: "wrong line" });
    expect(JSON.parse(use.body as string)).toEqual({ kind: "draft_copied", language: "it", event_key: "ek-22" });
  });

  it.each([
    [jsonResponse(503, { error: "data_unavailable" }), "data_unavailable"],
    [new TypeError("failed to fetch"), "network"],
    [new Response(null, { status: 302, headers: { Location: "/login" } }), "unauthorized"],
  ])("a failure is an ApiError with a code", async (response, code) => {
    stubFetch(response);
    await expect(api.me()).rejects.toMatchObject({ name: "ApiError", code });
    await expect(api.me()).rejects.toBeInstanceOf(ApiError);
  });

  it("sign-out waits for the calls still running (a late answer would renew the session)", async () => {
    let answer: (r: Response) => void = () => {};
    const order: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        order.push(`start ${url}`);
        if (url.includes("/events")) return new Promise<Response>((resolve) => (answer = resolve));
        return Promise.resolve(jsonResponse(200, { ok: true }));
      }),
    );
    const events = api.events("2025-06-16", "announced");
    await vi.waitFor(() => expect(order).toHaveLength(2)); // the day's status, then the events
    const out = api.signOut();
    await Promise.resolve();
    expect(order).toEqual(["start /api/ui/day-status?as_of=2025-06-16&mode=announced", "start /api/ui/events?as_of=2025-06-16&mode=announced"]);
    answer(jsonResponse(200, { items: [] }));
    await events;
    await out;
    expect(order.at(-1)).toBe("start /api/ui/sign-out");
  });

  it("a call started while signing out is not sent (its answer would renew the session)", async () => {
    const order: string[] = [];
    let answer: (r: Response) => void = () => undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        order.push(String(url));
        return url.endsWith("/sign-out") ? Promise.resolve(jsonResponse(200, { ok: true })) : new Promise<Response>((resolve) => (answer = resolve));
      }),
    );
    const first = api.users();
    const out = api.signOut();
    await expect(api.connections()).rejects.toMatchObject({ code: "unauthorized" });
    answer(jsonResponse(200, { users: [] }));
    await first;
    await out;
    expect(order).toEqual(["/api/ui/admin/users", "/api/ui/sign-out"]);
  });

  it("no answer in time is `timeout`", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => new Promise((_resolve, reject) => init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))))),
    );
    const pending = expect(api.me()).rejects.toMatchObject({ code: "timeout" });
    await vi.advanceTimersByTimeAsync(15_000);
    await pending;
    vi.useRealTimers();
  });
});

describe("Iadi's client on the engine's routes", () => {
  function route(answers: Record<string, unknown>) {
    const mock = vi.fn(async (url: string) => {
      const path = url.split("?")[0].replace("/api/ui", "");
      return jsonResponse(200, path === "/day-status" ? { state: "ready" } : answers[path]);
    });
    vi.stubGlobal("fetch", mock);
    return mock;
  }
  const data = (mock: ReturnType<typeof route>) => mock.mock.calls.map((c) => c[0]).filter((url) => !url.includes("/day-status"));

  it("listCases reads the day's items and latest decisions, with the day, and maps them", async () => {
    const fetchMock = route({ "/events": makeEvents([makeCard(1), makeCard(2)]), "/day-decisions": makeDecided(["announced-2", "reject"]) });
    const cases = await listCases({ asOf: DAY, mode: "with_slip" });
    // the two calls of one day share one status check
    expect(fetchMock.mock.calls.filter((c) => c[0].includes("/day-status"))).toHaveLength(1);
    expect(data(fetchMock).sort()).toEqual([
      `/api/ui/day-decisions?as_of=${DAY}&mode=with_slip`,
      `/api/ui/events?as_of=${DAY}&mode=with_slip`,
    ]);
    expect(cases.map((c) => [c.id, c.status])).toEqual([
      ["announced-1", "todo"],
      ["announced-2", "resolved"],
    ]);
  });

  it("getRisk and listSuppliers carry the day too", async () => {
    const fetchMock = route({ "/events": makeEvents([makeCard(1)]), "/suppliers": { as_of: DAY, total: 1, items: [makeSupplierRow(1)] } });
    expect((await getRisk({ asOf: DAY, mode: "announced" })).orders).toHaveLength(1);
    expect((await listSuppliers({ asOf: DAY, mode: "announced" }))[0].id).toBe("SUP-1");
    expect(data(fetchMock)).toEqual([`/api/ui/events?as_of=${DAY}&mode=announced`, `/api/ui/suppliers?as_of=${DAY}`]);
  });
});

describe("a day still computing (#51): polled, never a 10 s timeout", () => {
  function statuses(states: string[], data: unknown = makeEvents([makeCard(1)])) {
    const queue = [...states];
    const mock = vi.fn(async (url: string) => {
      if (url.includes("/day-status")) return jsonResponse(200, { as_of: DAY, mode: "announced", state: queue.shift() ?? "ready" });
      return jsonResponse(200, data);
    });
    vi.stubGlobal("fetch", mock);
    return mock;
  }

  it("asks again every DAY_POLL_MS while computing, says which day, then loads it", async () => {
    vi.useFakeTimers();
    try {
      const fetchMock = statuses(["computing", "computing", "ready"]);
      const seen: (string | undefined)[] = [];
      const stop = computingDay.subscribe(() => seen.push(computingDay.get()?.asOf));
      const events = api.events(DAY, "announced");
      await vi.advanceTimersByTimeAsync(0);
      expect(computingDay.get()).toEqual({ asOf: DAY, mode: "announced" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(DAY_POLL_MS);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(DAY_POLL_MS);
      expect((await events).items).toHaveLength(1);
      expect(fetchMock.mock.calls.map((c) => c[0].split("?")[0])).toEqual(["/api/ui/day-status", "/api/ui/day-status", "/api/ui/day-status", "/api/ui/events"]);
      expect(computingDay.get()).toBeNull();
      expect(seen.at(-1)).toBeUndefined();
      stop();
    } finally {
      vi.useRealTimers();
    }
  });

  it("failed, or a failing status call: the data call goes and gives the real answer", async () => {
    statuses(["failed"]);
    expect((await api.events(DAY, "announced")).items).toHaveLength(1);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => (url.includes("/day-status") ? jsonResponse(404, { error: "not_found" }) : jsonResponse(422, { error: "after_data" }))),
    );
    await expect(api.events(DAY, "announced")).rejects.toMatchObject({ code: "after_data" });
  });

  it("gives up after DAY_WAIT_MS with `timeout`", async () => {
    vi.useFakeTimers();
    try {
      statuses(Array(1000).fill("computing"));
      const pending = expect(api.customers(DAY, "announced")).rejects.toMatchObject({ code: "timeout" });
      await vi.advanceTimersByTimeAsync(DAY_WAIT_MS + DAY_POLL_MS);
      await pending;
      expect(computingDay.get()).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("calls that need no run do not ask", async () => {
    const fetchMock = statuses([]);
    await api.decisions(DAY, "announced-22");
    await api.suppliers(DAY);
    expect(fetchMock.mock.calls.some((c) => c[0].includes("/day-status"))).toBe(false);
  });
});
