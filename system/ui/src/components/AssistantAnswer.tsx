/** The assistant's questions and answers (the floating panel is components/Assistant.tsx). */
import type { AssistantAnswer, Lang, WhatIf } from "../api/engine";
import { fill, fmtDay, fmtNum } from "../format";
import { ui, type UiKey } from "../labels";
import { Est } from "../ui/States";

export const QUESTION_MAX = 500;

export type Built = { ok: true; question: string; whatIf?: WhatIf } | { ok: false; error: string };

/** The question to send, or why it cannot be sent. */
export function buildQuestion(text: string, lang: Lang): Built {
  const question = text.trim();
  if (!question) return { ok: false, error: ui[lang].typeQuestion };
  return { ok: true, question: question.slice(0, QUESTION_MAX) };
}

/**
 * The what-if from the date and the optional quantity, with the question in the UI language (the
 * agent reads the exact fields; the question only sets the answer's language).
 */
export function buildWhatIf(date: string, qtyRaw: string, lang: Lang): Built {
  const t = ui[lang];
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || Number.isNaN(Date.parse(date))) return { ok: false, error: t.pickDate };
  const text = qtyRaw.trim().replace(",", ".");
  if (!text) return { ok: true, whatIf: { date }, question: fill(t.whatIfQuestion, { date: fmtDay(date, lang) }) };
  const qty = Number(text);
  if (!Number.isFinite(qty) || qty <= 0) return { ok: false, error: t.badQty };
  return { ok: true, whatIf: { date, qty }, question: fill(t.whatIfQtyQuestion, { qty: fmtNum(qty, lang, 2), date: fmtDay(date, lang) }) };
}

function factValue(key: string, value: string | number | null, lang: Lang): string {
  if (value === null) return "—";
  if (typeof value === "number") return fmtNum(value, lang, 2);
  return (key.startsWith("action") || key.startsWith("urgency")) && value in ui[lang] ? ui[lang][value as UiKey] : value;
}

/** One answer of the engine's assistant: the text, who answered, the checked facts and tools. */
export function Answer({ answer, lang }: { answer: AssistantAnswer; lang: Lang }) {
  const t = ui[lang];
  const facts = Object.entries(answer.facts);
  return (
    <div className="assistant-answer" data-testid="assistant-answer">
      <p className="assistant-text">{answer.text}</p>
      <p className="assistant-meta" data-testid="assistant-source">
        {answer.source === "llm" ? fill(t.byModel, { model: answer.model ?? "—" }) : t.byRules}
        {answer.estimated && answer.tools_called.length > 0 && <Est lang={lang} />}
      </p>
      {answer.fallback_reason && <p className="assistant-meta">{fill(t.fallback, { why: answer.fallback_reason.replace(/_/g, " ") })}</p>}
      {!answer.numbers_ok && (
        <p className="inline-alert" role="alert">
          {t.numbersBad}
        </p>
      )}
      {facts.length > 0 && (
        <dl className="assistant-facts" aria-label={t.facts}>
          {facts.map(([key, value]) => (
            <div key={key}>
              <dt>{key.replace(/_/g, " ")}</dt>
              <dd>{factValue(key, value, lang)}</dd>
            </div>
          ))}
        </dl>
      )}
      {answer.tools_called.length > 0 && <p className="assistant-meta">{fill(t.toolsUsed, { tools: answer.tools_called.map((tool) => tool.name).join(", ") })}</p>}
    </div>
  );
}
