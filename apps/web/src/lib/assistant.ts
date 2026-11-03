/** Pure helpers of the assistant panel on the delay event (rule-based answers from the tools). */
import type { AssistantAnswer, WhatIfInput } from "@/lib/api/events";
import { anyProposalLabel } from "@/lib/events";
import { formatNumber } from "@/lib/format";
import { hasMessage, type T } from "@/lib/i18n/translate";

export const QUESTION_MAX = 500;

/** The suggestion buttons send their label as the question, in the UI language. */
export const SUGGESTIONS = { why: "assistant.why", customers: "assistant.customers" } as const;

/** Null when the question can be sent, else the message to show. */
export function questionError(question: string, t: T): string | null {
  const text = question.trim();
  if (!text) return t("assistant.typeQuestion");
  if (text.length > QUESTION_MAX) return t("assistant.tooLong", { max: QUESTION_MAX });
  return null;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export type WhatIfResult = { ok: true; whatIf: WhatIfInput; question: string } | { ok: false; error: string };

/**
 * The what-if fields from the date input and the optional quantity box, with the question sent
 * (in the UI language; the agent reads the exact fields, the question only sets the answer's language).
 */
export function buildWhatIf(date: string, qtyRaw: string, t: T): WhatIfResult {
  if (!ISO_DATE.test(date) || Number.isNaN(Date.parse(date))) return { ok: false, error: t("assistant.pickDate") };
  const qtyText = qtyRaw.trim().replace(",", ".");
  if (!qtyText) return { ok: true, whatIf: { date }, question: t("assistant.whatIfDate", { date }) };
  const qty = Number(qtyText);
  if (!Number.isFinite(qty) || qty <= 0) return { ok: false, error: t("assistant.badQty") };
  return { ok: true, whatIf: { date, qty }, question: t("assistant.whatIfQty", { qty, date }) };
}

export function factLabel(key: string, t: T): string {
  const messageKey = `fact.${key}`;
  if (hasMessage(messageKey)) return t(messageKey);
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function factValue(key: string, value: string | number | null, t: T): string {
  if (value === null) return "—";
  if (typeof value === "string" && key.startsWith("action")) return anyProposalLabel(value, t);
  if (typeof value === "string" && key.startsWith("urgency")) {
    const urgencyKey = `urgency.${value}`;
    return hasMessage(urgencyKey) ? t(urgencyKey) : value;
  }
  return typeof value === "number" ? formatNumber(value, t.locale) : value;
}

/** A tool's input on one line (nested tool outputs are already shown by reference). */
export function toolInputText(input: Record<string, unknown>): string {
  return JSON.stringify(input);
}

/** Who answered: the model (with its name) or the rules. */
export function answerSource(answer: Pick<AssistantAnswer, "source" | "model">, t: T): string {
  if (answer.source === "llm") return answer.model ? t("assistant.byModelNamed", { model: answer.model }) : t("assistant.byModel");
  return t("assistant.byRules");
}

/** The note shown when the model's answer was replaced by the rules' one, else null. */
export function fallbackNote(reason: string | null, t: T): string | null {
  if (!reason) return null;
  const key = `assistant.fb.${reason}`;
  const why = hasMessage(key) ? t(key) : reason.replaceAll("_", " ");
  return t("assistant.fallback", { why });
}
