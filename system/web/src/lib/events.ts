/** Pure helpers of the delay event routes (`/api/ui/events/*`): the key and the decision rules. */
import type { PlannerAction } from "@/lib/api/events";
import type { T } from "@/lib/i18n/translate";

/** Valid item key: `announced-<id>` or `predicted-<id>`. */
export function isEventKey(key: string): boolean {
  return /^(announced|predicted)-\d{1,12}$/.test(key);
}

export const REASON_MAX = 500;

/** Reject and edit need a reason; accept may go without. Returns an error message or null. */
export function decisionError(action: PlannerAction, reason: string, t: T): string | null {
  const text = reason.trim();
  if (text.length > REASON_MAX) return t("decision.tooLong", { max: REASON_MAX });
  if (action !== "accept" && !text) return t(action === "edit" ? "decision.reasonEdit" : "decision.reasonReject");
  return null;
}
