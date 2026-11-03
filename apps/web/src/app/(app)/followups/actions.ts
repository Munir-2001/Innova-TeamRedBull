"use server";

import { revalidatePath } from "next/cache";

import { AgentError, api } from "@/lib/api/client";
import { getT } from "@/lib/i18n/server";
import { can } from "@/lib/roles";
import { requireAccess } from "@/lib/session";

/** Who may decide on a follow-up: the capability `approve_drafts` (controllers and sales read). */
export type ActionResult = { ok: true } | { ok: false; error: string };

async function decider(): Promise<string> {
  const user = await requireAccess("/followups");
  if (!can(user, "approve_drafts")) throw new AgentError("only planners and admins can decide", 403);
  return user.email;
}

function validId(id: unknown): number {
  const n = Number(id);
  if (!Number.isInteger(n) || n <= 0) throw new AgentError("not an actionable follow-up", 400);
  return n;
}

async function run(fn: (actor: string) => Promise<unknown>): Promise<ActionResult> {
  try {
    await fn(await decider());
    revalidatePath("/followups");
    revalidatePath("/");
    return { ok: true };
  } catch (error) {
    const status = error instanceof AgentError ? error.status : 0;
    const t = await getT();
    const message =
      status === 403
        ? t("followups.onlyDeciders")
        : status === 409
          ? t("followups.alreadyDecided")
          : t("followups.saveFailed");
    return { ok: false, error: message };
  }
}

export async function approveFollowUp(id: string, edited?: { subject: string; body: string }): Promise<ActionResult> {
  return run(async (actor) => {
    const fid = validId(id);
    if (edited) await api.queueEdit(fid, actor, edited.subject.slice(0, 300), edited.body.slice(0, 10_000));
    await api.queueApprove(fid, actor);
  });
}

export async function approveMany(ids: string[]): Promise<ActionResult> {
  return run((actor) => api.queueBulkApprove(ids.slice(0, 200).map(validId), actor));
}

export async function rejectFollowUp(id: string, reason: string): Promise<ActionResult> {
  return run((actor) => api.queueReject(validId(id), actor, reason.trim().slice(0, 500) || "No reason"));
}

export async function undoFollowUp(ids: string[]): Promise<ActionResult> {
  return run(async (actor) => {
    for (const id of ids.slice(0, 200)) await api.queueUndo(validId(id), actor);
  });
}
