import "server-only";

import { cache } from "react";

import { NotFoundError, api } from "@/lib/api/client";
import type { EnabledSimClock } from "@/lib/api/sim";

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
