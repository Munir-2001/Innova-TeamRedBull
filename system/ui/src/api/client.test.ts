import { describe, expect, it, vi } from "vitest";

import { DAY, makeCard, makeDecided, makeEvents, makeSupplierRow } from "../test/fixtures";
import { ApiError, api, errorOf, getRisk, listCases, listSuppliers } from "./client";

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
      "/api/ui/events?as_of=2025-06-16&mode=announced",
      "/api/ui/events/announced-22?as_of=2025-06-16&mode=with_slip",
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
    const out = api.signOut();
    await Promise.resolve();
    expect(order).toEqual(["start /api/ui/events?as_of=2025-06-16&mode=announced"]);
    answer(jsonResponse(200, { items: [] }));
    await events;
    await out;
    expect(order.at(-1)).toBe("start /api/ui/sign-out");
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
      return jsonResponse(200, answers[path]);
    });
    vi.stubGlobal("fetch", mock);
    return mock;
  }

  it("listCases reads the day's items and latest decisions, with the day, and maps them", async () => {
    const fetchMock = route({ "/events": makeEvents([makeCard(1), makeCard(2)]), "/day-decisions": makeDecided(["announced-2", "reject"]) });
    const cases = await listCases({ asOf: DAY, mode: "with_slip" });
    expect(fetchMock.mock.calls.map((c) => c[0]).sort()).toEqual([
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
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([`/api/ui/events?as_of=${DAY}&mode=announced`, `/api/ui/suppliers?as_of=${DAY}`]);
  });
});
