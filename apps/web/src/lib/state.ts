import type { State } from "@/lib/api/schemas";

export type Tone = "ok" | "risk" | "late" | "wait" | "idle";

export const STATE_META: Record<State, { label: string; tone: Tone }> = {
  ordered: { label: "Ordered", tone: "wait" },
  awaiting_confirmation: { label: "Awaiting confirmation", tone: "wait" },
  confirmed_on_time: { label: "Confirmed on time", tone: "ok" },
  confirmed_late: { label: "Confirmed late", tone: "late" },
  at_risk: { label: "At risk", tone: "risk" },
  overdue: { label: "Overdue", tone: "late" },
  shipped: { label: "Shipped", tone: "ok" },
  received: { label: "Received", tone: "idle" },
  cancelled: { label: "Cancelled", tone: "idle" },
};

/** Tailwind classes per tone. Colour only for meaning: dots, stripes, soft pills. */
export const TONE_CLASS: Record<Tone, { dot: string; pill: string; text: string; stripe: string; bar: string }> = {
  ok: { dot: "bg-ok", pill: "tint-ok", text: "text-ok", stripe: "before:bg-ok", bar: "bg-ok" },
  risk: { dot: "bg-risk", pill: "tint-risk", text: "text-risk", stripe: "before:bg-risk", bar: "bg-risk" },
  late: { dot: "bg-late", pill: "tint-late", text: "text-late", stripe: "before:bg-late", bar: "bg-late" },
  wait: { dot: "bg-wait", pill: "tint-wait", text: "text-wait", stripe: "before:bg-wait", bar: "bg-wait" },
  idle: { dot: "bg-idle", pill: "tint-idle", text: "text-idle", stripe: "before:bg-idle", bar: "bg-idle" },
};

/** Gap tone: early/on time is quiet, small slips are amber, real slips red. */
export function gapTone(gapWd: number | null): Tone {
  if (gapWd === null) return "idle";
  if (gapWd <= 0) return "ok";
  return gapWd <= 3 ? "risk" : "late";
}

export function riskTone(score: number | null): Tone {
  if (score === null) return "idle";
  if (score >= 70) return "late";
  return score >= 40 ? "risk" : "ok";
}
