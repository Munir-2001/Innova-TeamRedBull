/** Pure helpers of the assistant panel on the delay event (rule-based answers from the tools). */
import type { AssistantAnswer, WhatIfInput } from "@/lib/api/events";
import { anyProposalLabel } from "@/lib/events";

export const QUESTION_MAX = 500;

export const SUGGESTIONS = {
  why: "Why this urgency?",
  customers: "Which customers are late?",
} as const;

/** Null when the question can be sent, else the message to show. */
export function questionError(question: string): string | null {
  const text = question.trim();
  if (!text) return "Type a question";
  if (text.length > QUESTION_MAX) return `Keep the question under ${QUESTION_MAX} characters`;
  return null;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export type WhatIfResult = { ok: true; whatIf: WhatIfInput; question: string } | { ok: false; error: string };

/** The what-if fields from the date input and the optional quantity box, with the question sent. */
export function buildWhatIf(date: string, qtyRaw: string): WhatIfResult {
  if (!ISO_DATE.test(date) || Number.isNaN(Date.parse(date))) return { ok: false, error: "Pick an arrival date" };
  const qtyText = qtyRaw.trim().replace(",", ".");
  if (!qtyText) return { ok: true, whatIf: { date }, question: `What if it arrives on ${date}?` };
  const qty = Number(qtyText);
  if (!Number.isFinite(qty) || qty <= 0) return { ok: false, error: "The quantity must be a positive number" };
  return { ok: true, whatIf: { date, qty }, question: `What if ${qty} pcs arrive on ${date}?` };
}

const FACT_LABEL: Record<string, string> = {
  urgency: "Urgency",
  action: "Action",
  customer_lines_late: "Customer lines late",
  customers_late: "Customers late",
  worst_margin_days: "Worst margin (days)",
  max_delay_days: "Max delay (days)",
  priority: "Priority",
  listed: "Listed",
  more: "Not listed",
  arrivals_now: "Arrival now",
  arrivals_what_if: "Arrival in the what-if",
  customer_lines_late_now: "Customer lines late now",
  customer_lines_late_what_if: "Customer lines late in the what-if",
  demands_hit_now: "Demands hit now",
  demands_hit_what_if: "Demands hit in the what-if",
  worst_margin_days_now: "Worst margin now (days)",
  worst_margin_days_what_if: "Worst margin in the what-if (days)",
  action_now: "Action now",
  action_what_if: "Action in the what-if",
  urgency_now: "Urgency now",
  urgency_what_if: "Urgency in the what-if",
};

export function factLabel(key: string): string {
  if (Object.hasOwn(FACT_LABEL, key)) return FACT_LABEL[key];
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function factValue(key: string, value: string | number | null): string {
  if (value === null) return "—";
  if (typeof value === "string" && key.startsWith("action")) return anyProposalLabel(value);
  return String(value);
}

/** A tool's input on one line (nested tool outputs are already shown by reference). */
export function toolInputText(input: Record<string, unknown>): string {
  return JSON.stringify(input);
}

const FALLBACK_TEXT: Record<string, string> = {
  timeout: "the model took too long",
  provider_error: "the model could not be reached",
  too_many_tools: "the model asked for too many tools",
  forbidden_tool: "the model asked for a tool it may not use",
  unknown_tool: "the model asked for an unknown tool",
  bad_args: "the model sent invalid tool arguments",
  empty_answer: "the model gave no answer",
  numbers_check: "a number of the model's answer was not in the tool outputs",
};

/** Who answered: the model (with its name) or the rules. */
export function answerSource(answer: Pick<AssistantAnswer, "source" | "model">): string {
  if (answer.source === "llm") return answer.model ? `Answered by the model (${answer.model})` : "Answered by the model";
  return "Answered by the rules";
}

/** The note shown when the model's answer was replaced by the rules' one, else null. */
export function fallbackNote(reason: string | null): string | null {
  if (!reason) return null;
  const why = Object.hasOwn(FALLBACK_TEXT, reason) ? FALLBACK_TEXT[reason] : reason.replaceAll("_", " ");
  return `The model's answer was not used (${why}); this is the rule-based answer.`;
}
