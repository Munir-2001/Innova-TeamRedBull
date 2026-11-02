"use server";

import { revalidatePath } from "next/cache";

import { AgentError, api } from "@/lib/api/client";
import { MODES, PLANNER_ACTIONS, type ArrivalMode, type PlannerAction } from "@/lib/api/events";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { decisionError, isEventKey } from "@/lib/events";
import { requireAccess } from "@/lib/session";

/** Who may decide on a proposal: the same roles as follow-ups (controllers read). */
const DECIDERS = new Set(["planner", "admin"]);

export type DecisionResult =
  | { ok: true; entryId: number; loggedAt: string }
  | { ok: false; error: string };

/**
 * Record the planner's decision on an item's proposal: one append-only audit row through the
 * agent (internal token added here, server-side). Nothing is sent and no ERP date is written.
 */
export async function decideEvent(input: {
  key: string;
  asOf: string;
  mode: ArrivalMode;
  action: PlannerAction;
  reason: string;
}): Promise<DecisionResult> {
  const user = await requireAccess("/events");
  if (!DECIDERS.has(user.role)) return { ok: false, error: "Only planners and admins can decide" };
  if (!isEventKey(input.key)) return { ok: false, error: "Unknown item" };
  if (!(PLANNER_ACTIONS as readonly string[]).includes(input.action)) return { ok: false, error: "Unknown decision" };
  const mode: ArrivalMode = (MODES as readonly string[]).includes(input.mode) ? input.mode : "announced";
  const invalid = decisionError(input.action, input.reason);
  if (invalid) return { ok: false, error: invalid };
  const asOf = resolveAsOf(input.asOf, todayInRome());
  try {
    const logged = await api.eventDecide(asOf, input.key, mode, {
      planner_action: input.action,
      reason: input.reason.trim(),
      actor: user.email,
    });
    revalidatePath(`/events/${input.key}`);
    return { ok: true, entryId: logged.entry_id, loggedAt: logged.logged_at };
  } catch (error) {
    const status = error instanceof AgentError ? error.status : 0;
    if (status === 404) return { ok: false, error: "This item is not in the day's list any more" };
    return { ok: false, error: "Could not save — try again" };
  }
}
