import { useId, useState } from "react";

import { ApiError, api } from "../api/client";
import type { AssistantAnswer, Lang, Mode, WhatIf } from "../api/types";
import { fill, fmtDay, fmtNum } from "../format";
import { ui, type UiKey } from "../i18n";
import { Icon } from "../ui/Icon";
import { Est, errorText } from "../ui/States";

export const QUESTION_MAX = 500;

type Built = { ok: true; question: string; whatIf?: WhatIf } | { ok: false; error: string };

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

function Answer({ answer, lang }: { answer: AssistantAnswer; lang: Lang }) {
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

/**
 * The assistant on the delay event (screen 5): why, which customers, what if, or a free question.
 * The server's agent answers from the engine's tools (rule-based, or its model loop behind the
 * provider interface); nothing is changed and nothing is sent. One request per click.
 */
export function AssistantPanel({ eventKey, asOf, mode, lang, defaultDate }: { eventKey: string; asOf: string; mode: Mode; lang: Lang; defaultDate: string | null }) {
  const t = ui[lang];
  const id = useId();
  const [question, setQuestion] = useState("");
  const [date, setDate] = useState(defaultDate ?? "");
  const [qty, setQty] = useState("");
  const [answer, setAnswer] = useState<AssistantAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const send = (built: Built) => {
    if (!built.ok) {
      setError(built.error);
      return;
    }
    setError(null);
    setPending(true);
    api.ask(asOf, eventKey, mode, { question: built.question, ...(built.whatIf ? { what_if: built.whatIf } : {}), lang }).then(
      (result) => {
        setPending(false);
        setAnswer(result);
      },
      (failure: unknown) => {
        setPending(false);
        setError(errorText(failure instanceof ApiError ? failure.code : "agent_error", lang, asOf));
      },
    );
  };

  return (
    <section className="detail-section assistant-section" aria-label={t.assistantTitle}>
      <div className="detail-section-title">
        <div>
          <span className="detail-label">06 · {t.assistant}</span>
          <h2>{t.assistantTitle}</h2>
        </div>
      </div>
      <div className="assistant-quick">
        <button className="state-action" disabled={pending} onClick={() => send(buildQuestion(t.askWhy, lang))}>
          <Icon name="spark" size={14} />
          {t.askWhy}
        </button>
        <button className="state-action" disabled={pending} onClick={() => send(buildQuestion(t.askCustomers, lang))}>
          <Icon name="user" size={14} />
          {t.askCustomers}
        </button>
      </div>
      <div className="assistant-whatif">
        <label>
          <span>{t.arrivalDate}</span>
          <input type="date" value={date} onChange={(event) => setDate(event.target.value)} />
        </label>
        <label>
          <span>{t.qtyLabel}</span>
          <input inputMode="decimal" value={qty} onChange={(event) => setQty(event.target.value)} />
        </label>
        <button className="state-action" disabled={pending} onClick={() => send(buildWhatIf(date, qty, lang))}>
          <Icon name="clock" size={14} />
          {t.whatIf}
        </button>
      </div>
      <form
        className="assistant-ask"
        onSubmit={(event) => {
          event.preventDefault();
          send(buildQuestion(question, lang));
        }}
      >
        <label htmlFor={`${id}-q`} className="sr-only">
          {t.question}
        </label>
        <input id={`${id}-q`} value={question} maxLength={QUESTION_MAX} placeholder={t.placeholder} onChange={(event) => setQuestion(event.target.value)} />
        <button type="submit" className="state-action" disabled={pending}>
          <Icon name="send" size={14} />
          {t.ask}
        </button>
      </form>
      {error && (
        <p className="inline-alert" role="alert">
          {error}
        </p>
      )}
      <div aria-live="polite" aria-busy={pending}>
        {pending ? <p className="assistant-meta">{t.asking}</p> : answer && <Answer answer={answer} lang={lang} />}
      </div>
      <p className="assistant-meta">{t.assistantFooter}</p>
    </section>
  );
}
