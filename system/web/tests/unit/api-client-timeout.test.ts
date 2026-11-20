import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/user-header", () => ({ userHeader: async () => ({}) }));

import { META_TIMEOUT_MS, TIMEOUT_MS, api } from "@/lib/api/client";

const META = {
  export_date: "2025-12-31",
  last_complete_day: "2025-12-31",
  last_day_with_items: "2025-12-30",
  synthetic: true,
  tables: [],
  risk: { scored_by: "s", selection: "top_k=50" },
};
const EVENTS = { as_of: "2025-12-30", mode: "announced", summary: {}, items: [] };

describe("agent call limits", () => {
  beforeEach(() => {
    vi.stubEnv("AGENT_API_URL", "http://agent:8000");
    vi.stubEnv("INTERNAL_API_TOKEN", "t");
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it.each([
    ["events-meta waits for the engine build: the longer limit", () => api.eventsMeta(), META, META_TIMEOUT_MS],
    ["a day's events: the usual limit", () => api.events("2025-12-30", "announced", "all"), EVENTS, TIMEOUT_MS],
  ])("%s", async (_name, call, body, limit) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })));
    const timeout = vi.spyOn(AbortSignal, "timeout");
    await call().catch(() => undefined); // only the limit matters here, not the schema
    expect(timeout).toHaveBeenCalledWith(limit);
  });

  it("the meta limit stays above the cold build, the usual one is unchanged", () => {
    expect(TIMEOUT_MS).toBe(10_000);
    expect(META_TIMEOUT_MS).toBeGreaterThanOrEqual(2 * 13_000);
  });
});
