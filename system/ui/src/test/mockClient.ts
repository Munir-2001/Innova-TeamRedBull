/**
 * The client module for page tests: every engine route of `api` is a `vi.fn()`, and Iadi's
 * client functions run the real adapter over those mocks, so a page test checks the whole path
 * engine answer → adapter → her page. Use inside `vi.mock("…/api/client", …)`.
 */
import { vi } from "vitest";

import { casesFrom, riskFrom, suppliersFrom } from "../api/adapt";
import type * as Client from "../api/client";

export function mockClient(real: typeof Client): typeof Client {
  const api = Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) as unknown as typeof real.api;
  return {
    ...real,
    api,
    listCases: async (day) => casesFrom(await api.events(day.asOf, day.mode), await api.dayDecisions(day.asOf, day.mode)),
    getRisk: async (day) => riskFrom(await api.events(day.asOf, day.mode)),
    listSuppliers: async (day) => suppliersFrom(await api.suppliers(day.asOf)),
  };
}
