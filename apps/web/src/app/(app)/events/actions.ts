"use server";

import { revalidatePath } from "next/cache";

import { AgentError, api } from "@/lib/api/client";
import {
  MODES,
  PLANNER_ACTIONS,
  WhatIfInput,
  type ArrivalMode,
  type AssistantAnswer,
  type PlannerAction,
} from "@/lib/api/events";
import { questionError } from "@/lib/assistant";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { canResetDemo } from "@/lib/demo";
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

export type AssistantResult = { ok: true; answer: AssistantAnswer } | { ok: false; error: string };

/**
 * Ask the assistant about one item: the agent routes the question to its tools and answers from
 * their outputs (internal token added here, server-side). Read-only: nothing is sent or logged.
 */
export async function askAssistant(input: {
  key: string;
  asOf: string;
  mode: ArrivalMode;
  question: string;
  whatIf?: WhatIfInput;
}): Promise<AssistantResult> {
  await requireAccess("/events");
  if (!isEventKey(input.key)) return { ok: false, error: "Unknown item" };
  const invalid = questionError(input.question);
  if (invalid) return { ok: false, error: invalid };
  const whatIf = input.whatIf === undefined ? undefined : WhatIfInput.safeParse(input.whatIf);
  if (whatIf && !whatIf.success) return { ok: false, error: "Check the what-if date and quantity" };
  const mode: ArrivalMode = (MODES as readonly string[]).includes(input.mode) ? input.mode : "announced";
  const asOf = resolveAsOf(input.asOf, todayInRome());
  try {
    const answer = await api.eventAssistant(asOf, input.key, mode, {
      question: input.question.trim(),
      ...(whatIf?.success ? { what_if: whatIf.data } : {}),
    });
    return { ok: true, answer };
  } catch (error) {
    const status = error instanceof AgentError ? error.status : 0;
    if (status === 404) return { ok: false, error: "This item is not in the day's list any more" };
    if (status === 422) return { ok: false, error: "The assistant could not read this question" };
    return { ok: false, error: "The assistant is unavailable — try again" };
  }
}

export type DemoResetResult = { ok: true; anchor: string; hidden: number } | { ok: false; error: string };

/**
 * Reset the demo (synthetic package only): the agent appends one marker to the audit log that
 * hides the demo cases' decisions (nothing is deleted); the page then goes back to the anchor day.
 */
export async function resetDemo(): Promise<DemoResetResult> {
  const user = await requireAccess("/");
  if (!canResetDemo(user.role)) return { ok: false, error: "Only planners and admins can reset the demo" };
  try {
    const out = await api.demoReset(user.email);
    revalidatePath("/");
    revalidatePath("/events/[key]", "page");
    return { ok: true, anchor: out.anchor, hidden: out.hidden };
  } catch (error) {
    const status = error instanceof AgentError ? error.status : 0;
    if (status === 409) return { ok: false, error: "Reset works only on the synthetic demo data" };
    return { ok: false, error: "Could not reset — try again" };
  }
}
