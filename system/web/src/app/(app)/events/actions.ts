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
import { isDraftUse, type DraftUse } from "@/lib/drafts";
import { decisionError, decisionFailure, isEventKey } from "@/lib/events";
import { isLocale, type Locale } from "@/lib/i18n/config";
import { getT } from "@/lib/i18n/server";
import { can } from "@/lib/roles";
import { requireAccess } from "@/lib/session";


export type DecisionResult =
  | { ok: true; entryId: number; loggedAt: string }
  | { ok: false; error: string };

/**
 * Record the planner's decision on an item's proposal: one append-only audit row through the
 * agent (internal token added here, server-side). Nothing is sent and no ERP date is written.
 */
export async function decideEvent(input: {
  key: string;
  /** the item's stable `event_key` as the page showed it */
  eventKey: string;
  asOf: string;
  mode: ArrivalMode;
  action: PlannerAction;
  reason: string;
}): Promise<DecisionResult> {
  const user = await requireAccess("/events");
  const t = await getT();
  if (!can(user, "act_on_events")) return { ok: false, error: t("decision.onlyDeciders") };
  if (!isEventKey(input.key) || !input.eventKey) return { ok: false, error: t("decision.unknownItem") };
  if (!(PLANNER_ACTIONS as readonly string[]).includes(input.action)) return { ok: false, error: t("decision.unknownDecision") };
  const mode: ArrivalMode = (MODES as readonly string[]).includes(input.mode) ? input.mode : "announced";
  const invalid = decisionError(input.action, input.reason, t);
  if (invalid) return { ok: false, error: invalid };
  const asOf = resolveAsOf(input.asOf, todayInRome());
  try {
    const logged = await api.eventDecide(asOf, input.key, mode, {
      planner_action: input.action,
      event_key: input.eventKey,
      reason: input.reason.trim(),
      actor: user.email,
    });
    revalidatePath(`/events/${input.key}`);
    return { ok: true, entryId: logged.entry_id, loggedAt: logged.logged_at };
  } catch (error) {
    return { ok: false, error: decisionFailure(error instanceof AgentError ? error.status : 0, t) };
  }
}

export type AssistantResult = { ok: true; answer: AssistantAnswer } | { ok: false; error: string };

/**
 * Ask the assistant about one item: the agent routes the question to its tools and answers from
 * their outputs (internal token added here, server-side). Nothing is sent; the agent appends one
 * `agent_run` audit row per answer (counts and names, never the question or the answer).
 */
export async function askAssistant(input: {
  key: string;
  asOf: string;
  mode: ArrivalMode;
  question: string;
  whatIf?: WhatIfInput;
  /** The UI language: the answer's language when the question's is ambiguous. */
  lang?: Locale;
}): Promise<AssistantResult> {
  const user = await requireAccess("/events");
  const t = await getT();
  if (!isEventKey(input.key)) return { ok: false, error: t("decision.unknownItem") };
  const invalid = questionError(input.question, t);
  if (invalid) return { ok: false, error: invalid };
  const whatIf = input.whatIf === undefined ? undefined : WhatIfInput.safeParse(input.whatIf);
  if (whatIf && !whatIf.success) return { ok: false, error: t("assistant.badWhatIf") };
  const mode: ArrivalMode = (MODES as readonly string[]).includes(input.mode) ? input.mode : "announced";
  const asOf = resolveAsOf(input.asOf, todayInRome());
  try {
    const answer = await api.eventAssistant(asOf, input.key, mode, {
      question: input.question.trim(),
      ...(whatIf?.success ? { what_if: whatIf.data } : {}),
      lang: isLocale(input.lang) ? input.lang : t.locale,
      actor: user.email,
    });
    return { ok: true, answer };
  } catch (error) {
    const status = error instanceof AgentError ? error.status : 0;
    if (status === 404) return { ok: false, error: t("decision.gone") };
    if (status === 422) return { ok: false, error: t("assistant.unreadable") };
    return { ok: false, error: t("assistant.unavailable") };
  }
}

export type DraftUseResult = { ok: true; entryId: number } | { ok: false; error: string };

/**
 * Log that the planner copied the supplier draft or opened it in their mail app: one append-only
 * audit row through the agent (no draft text stored). Nothing is sent by the tool.
 */
export async function logDraftUse(input: {
  key: string;
  /** the item's stable `event_key` as the page showed it (409 from the agent when it moved) */
  eventKey: string;
  asOf: string;
  mode: string;
  kind: DraftUse;
  language: Locale;
}): Promise<DraftUseResult> {
  const user = await requireAccess("/events");
  const t = await getT();
  if (!can(user, "act_on_events")) return { ok: false, error: t("draft.notLogged") };
  if (!isEventKey(input.key) || !input.eventKey) return { ok: false, error: t("decision.unknownItem") };
  if (!isDraftUse(input.kind) || !isLocale(input.language)) return { ok: false, error: t("draft.notLogged") };
  const mode: ArrivalMode = (MODES as readonly string[]).includes(input.mode) ? (input.mode as ArrivalMode) : "announced";
  const asOf = resolveAsOf(input.asOf, todayInRome());
  try {
    const out = await api.eventDraftUse(asOf, input.key, mode, {
      kind: input.kind,
      language: input.language,
      event_key: input.eventKey,
      actor: user.email,
    });
    return { ok: true, entryId: out.entry_id };
  } catch {
    return { ok: false, error: t("draft.notLogged") };
  }
}

export type DemoResetResult = { ok: true; anchor: string; hidden: number } | { ok: false; error: string };

/**
 * Reset the demo (synthetic package only): the agent appends one marker to the audit log that
 * hides the demo cases' decisions (nothing is deleted); the page then goes back to the anchor day.
 */
export async function resetDemo(): Promise<DemoResetResult> {
  const user = await requireAccess("/");
  const t = await getT();
  if (!canResetDemo(user)) return { ok: false, error: t("demo.onlyResetters") };
  try {
    const out = await api.demoReset(user.email);
    revalidatePath("/");
    revalidatePath("/events/[key]", "page");
    return { ok: true, anchor: out.anchor, hidden: out.hidden };
  } catch (error) {
    const status = error instanceof AgentError ? error.status : 0;
    if (status === 409) return { ok: false, error: t("demo.onlySynthetic") };
    return { ok: false, error: t("demo.resetFailed") };
  }
}
