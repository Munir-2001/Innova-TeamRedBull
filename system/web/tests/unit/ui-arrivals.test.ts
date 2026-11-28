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
  return {
    AgentError,
    NotFoundError: class extends AgentError {},
    getApiUser: vi.fn(),
    getSimClock: vi.fn(),
    api: { eventsMeta: vi.fn(), arrivals: vi.fn() },
  };
});

vi.mock("@/lib/session", () => ({ getApiUser: mocks.getApiUser }));
vi.mock("@/auth", () => ({ signOut: vi.fn() }));
vi.mock("@/lib/request-context", () => ({ getSimClock: mocks.getSimClock }));
vi.mock("@/lib/api/client", () => ({ AgentError: mocks.AgentError, NotFoundError: mocks.NotFoundError, api: mocks.api }));

import { ArrivalsResponse } from "@/lib/api/events";
import { getArrivals, uiRoute } from "@/lib/ui-api";

const BASE = "http://localhost:3000";
const DAY = "2025-06-18";
const PLANNER = { id: "7", name: "Test Planner", email: "planner@e2e.example", role: "planner", capabilities: ["act_on_events"], scoped: false };
const SALES = { ...PLANNER, email: "sales@e2e.example", role: "sales", capabilities: ["export", "view_customers"] };
const noParams = { params: Promise.resolve({}) };
const route = uiRoute({ name: "arrivals", screen: "today" }, getArrivals);
const ANSWER = {
  as_of: DAY,
  available: true,
  items: [{ email_id: "m-0123", kind: "delay", received_at: "2026-11-27T09:30:00", sent_date: DAY, n_events: 1, n_documents: 0 }],
};

function get(path: string): Request {
  return new Request(`${BASE}${path}`, { headers: { host: "localhost:3000" } });
}

async function codeOf(response: Response): Promise<[number, unknown]> {
  return [response.status, ((await response.json()) as { error?: unknown }).error];
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.getApiUser.mockResolvedValue(PLANNER);
  mocks.getSimClock.mockResolvedValue(null);
  mocks.api.eventsMeta.mockResolvedValue({ export_date: "2025-12-31", last_complete_day: "2025-12-30", synthetic: true });
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("the mail listener's arrivals (the New marks)", () => {
  it("passes the day to the agent and needs it", async () => {
    mocks.api.arrivals.mockResolvedValue(ANSWER);
    const response = await route(get(`/api/ui/arrivals?as_of=${DAY}`), noParams);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(ANSWER);
    expect(mocks.api.arrivals).toHaveBeenCalledWith(DAY);
    expect(await codeOf(await route(get("/api/ui/arrivals"), noParams))).toEqual([400, "bad_as_of"]);
  });

  it("is not a sales screen", async () => {
    mocks.getApiUser.mockResolvedValue(SALES);
    expect(await codeOf(await route(get(`/api/ui/arrivals?as_of=${DAY}`), noParams))).toEqual([403, "forbidden"]);
    expect(mocks.api.arrivals).not.toHaveBeenCalled();
  });

  it("validates the agent's answer", () => {
    expect(ArrivalsResponse.safeParse(ANSWER).success).toBe(true);
    expect(ArrivalsResponse.safeParse({ ...ANSWER, items: [{ ...ANSWER.items[0], kind: "other" }] }).success).toBe(false);
  });
});
