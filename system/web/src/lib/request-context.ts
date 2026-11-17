import "server-only";

import { headers } from "next/headers";
import { cache } from "react";

import { NotFoundError, api } from "@/lib/api/client";
import type { EnabledSimClock } from "@/lib/api/sim";
import { resolveAsOf, todayInRome } from "@/lib/asof";

export const AS_OF_HEADER = "x-innova-as-of";
export const PATH_HEADER = "x-innova-path";

export type AsOfContext = { asOf: string; today: string; replay: boolean; sim: EnabledSimClock | null };

/**
 * The simulation clock (#51), once per request; null when simulation mode is off. An agent
 * without the endpoint (404) has no simulation; any other failure surfaces.
 */
export const getSimClock = cache(async (): Promise<EnabledSimClock | null> => {
  try {
    const clock = await api.simClock();
    return clock.enabled ? clock : null;
  } catch (error) {
    if (error instanceof NotFoundError) return null;
    throw error;
  }
});

/**
 * as_of for this request (set by the proxy from ?as_of=), validated; defaults to today. In
 * simulation mode "today" is the simulated day, so every default and bound follows the clock.
 */
export const getAsOf = cache(async (): Promise<AsOfContext> => {
  const sim = await getSimClock();
  const today = sim ? sim.day : todayInRome();
  const asOf = resolveAsOf((await headers()).get(AS_OF_HEADER), today);
  return { asOf, today, replay: asOf !== today, sim };
});
