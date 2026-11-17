"use server";

import { revalidatePath } from "next/cache";

import { AgentError, api } from "@/lib/api/client";
import { getT } from "@/lib/i18n/server";
import { getSimClock } from "@/lib/request-context";
import { requireUser } from "@/lib/session";
import { canMoveClock, clockFailure, isSimDay } from "@/lib/sim";

export type ClockResult = { ok: true; day: string } | { ok: false; error: string };

/**
 * Move the simulated day (#51): one appended `sim_clock_set` audit row through the agent
 * (internal token added here, server-side). Admin and mrp_controller only; nothing else is
 * written and nothing is sent.
 */
export async function setSimClock(day: string): Promise<ClockResult> {
  const user = await requireUser();
  const t = await getT();
  if (!canMoveClock(user.role)) return { ok: false, error: t("sim.onlyClock") };
  const sim = await getSimClock();
  if (!sim) return { ok: false, error: t("sim.clockFailed") };
  if (!isSimDay(day, sim)) return { ok: false, error: t("sim.outOfRange") };
  try {
    const clock = await api.setSimClock(day, user.email);
    // every page's default as_of is the simulated day
    revalidatePath("/", "layout");
    return { ok: true, day: clock.enabled ? clock.day : day };
  } catch (error) {
    if (!(error instanceof AgentError)) throw error;
    return { ok: false, error: clockFailure(error.status, t) };
  }
}
