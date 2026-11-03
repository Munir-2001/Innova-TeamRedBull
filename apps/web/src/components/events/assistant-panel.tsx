"use client";

import { CalendarClockIcon, HelpCircleIcon, SendIcon, UsersIcon } from "lucide-react";
import { useId, useState, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { ArrivalMode, AssistantAnswer, WhatIfInput } from "@/lib/api/events";
import {
  answerSource,
  buildWhatIf,
  factLabel,
  factValue,
  fallbackNote,
  QUESTION_MAX,
  questionError,
  SUGGESTIONS,
  toolInputText,
} from "@/lib/assistant";
import { useLocale, useT } from "@/lib/i18n/client";

import { askAssistant } from "@/app/(app)/events/actions";

function Answer({ answer }: { answer: AssistantAnswer }) {
  const t = useT();
  const facts = Object.entries(answer.facts);
  const tools = answer.tools_called.map((t) => t.name);
  const fallback = fallbackNote(answer.fallback_reason, t);
  return (
    <div className="flex flex-col gap-3" data-testid="assistant-answer">
      <p className="text-sm whitespace-pre-line">{answer.text}</p>
      <p className="text-xs text-muted-foreground" data-testid="assistant-source">
        {answerSource(answer, t)}
      </p>
      {fallback ? <p className="text-xs text-muted-foreground">{fallback}</p> : null}
      {answer.estimated && answer.tools_called.length ? <p className="text-xs text-muted-foreground">{t("assistant.estimate")}</p> : null}
      {!answer.numbers_ok ? (
        <p role="alert" className="text-xs text-destructive">
          {t("assistant.numbersBad")}
        </p>
      ) : null}
      {facts.length ? (
        <dl aria-label={t("assistant.facts")} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 rounded-lg border bg-muted/30 px-3 py-2 text-sm">
          {facts.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-muted-foreground">{factLabel(key, t)}</dt>
              <dd className="text-right tabular-nums">{factValue(key, value, t)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {tools.length ? (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer select-none">{t("assistant.toolsUsed", { tools: tools.join(", ") })}</summary>
          <ol className="mt-1.5 flex flex-col gap-1 pl-4">
            {answer.tools_called.map((t, i) => (
              <li key={i} className="list-decimal">
                <span className="font-medium text-foreground">{t.name}</span> <code className="font-mono break-all">{toolInputText(t.input)}</code>
              </li>
            ))}
          </ol>
        </details>
      ) : (
        <p className="text-xs text-muted-foreground">{t("assistant.toolsNone")}</p>
      )}
    </div>
  );
}

/** Ask the engine's tools about this delay: why, what if, which customers. Read-only. */
export function AssistantPanel({
  eventKey,
  asOf,
  mode,
  defaultDate,
}: {
  eventKey: string;
  asOf: string;
  mode: ArrivalMode;
  defaultDate: string | null;
}) {
  const t = useT();
  const locale = useLocale();
  const id = useId();
  const [question, setQuestion] = useState("");
  const [date, setDate] = useState(defaultDate ?? "");
  const [qty, setQty] = useState("");
  const [answer, setAnswer] = useState<AssistantAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();

  function ask(text: string, whatIf?: WhatIfInput) {
    const invalid = questionError(text, t);
    if (invalid) {
      setError(invalid);
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await askAssistant({ key: eventKey, asOf, mode, question: text, whatIf, lang: locale });
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setAnswer(result.answer);
    });
  }

  function askWhatIf() {
    const built = buildWhatIf(date, qty, t);
    if (!built.ok) {
      setError(built.error);
      return;
    }
    ask(built.question, built.whatIf);
  }

  return (
    <div className="flex flex-col gap-4 p-5">
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={pending} onClick={() => ask(t(SUGGESTIONS.why))}>
          <HelpCircleIcon data-icon="inline-start" /> {t(SUGGESTIONS.why)}
        </Button>
        <Button size="sm" variant="outline" disabled={pending} onClick={() => ask(t(SUGGESTIONS.customers))}>
          <UsersIcon data-icon="inline-start" /> {t(SUGGESTIONS.customers)}
        </Button>
      </div>

      <div className="flex flex-wrap items-end gap-2">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-date`}>{t("assistant.arrivalDate")}</Label>
          <Input id={`${id}-date`} type="date" value={date} onChange={(e) => setDate(e.target.value)} className="w-40" />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-qty`}>{t("assistant.qty")}</Label>
          <Input id={`${id}-qty`} inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} placeholder={t("assistant.qtyAll")} className="w-24" />
        </div>
        <Button size="sm" variant="outline" disabled={pending} onClick={askWhatIf}>
          <CalendarClockIcon data-icon="inline-start" /> {t("assistant.whatIf")}
        </Button>
      </div>

      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          ask(question);
        }}
      >
        <Label htmlFor={`${id}-question`} className="sr-only">
          {t("assistant.question")}
        </Label>
        <Input
          id={`${id}-question`}
          value={question}
          maxLength={QUESTION_MAX}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={t("assistant.placeholder")}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
        />
        <Button type="submit" size="sm" disabled={pending}>
          <SendIcon data-icon="inline-start" /> {t("assistant.ask")}
        </Button>
      </form>

      {error ? (
        <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}

      <div aria-live="polite" aria-busy={pending}>
        {pending ? <p className="text-sm text-muted-foreground">{t("assistant.asking")}</p> : answer ? <Answer answer={answer} /> : null}
      </div>

      <p className="text-xs text-muted-foreground">{t("assistant.footer")}</p>
    </div>
  );
}
