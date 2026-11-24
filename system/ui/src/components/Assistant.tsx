// The assistant: Iadi's floating heron ("Airone") and chat panel, on the opened case only. It asks
// the engine's assistant for this item (POST /api/ui/events/<key>/assistant): why the proposal,
// which customers, what if it arrives on a date (and quantity), or a free question. The answers
// come from the engine's tools (rules, or the model loop the agent runs behind its provider
// interface); nothing is changed and nothing is sent. One request per click; the conversation
// stays on this page only and starts again on another case or language.
import { useEffect, useId, useRef, useState } from "react";

import { ApiError, api, type Day } from "../api/client";
import type { AssistantAnswer, Lang } from "../api/engine";
import { ui } from "../labels";
import { Answer, QUESTION_MAX, buildQuestion, buildWhatIf, type Built } from "./AssistantAnswer";
import { Icon } from "../ui/Icon";
import { errorText } from "../ui/States";
import { AVATAR_NAME, AssistantAvatar } from "./AssistantAvatar";

type Msg = { role: "user"; text: string } | { role: "assistant"; answer: AssistantAnswer } | { role: "error"; text: string };

export function Assistant({ eventKey, day, lang, defaultDate }: { eventKey: string; day: Day; lang: Lang; defaultDate: string | null }) {
  const t = ui[lang];
  const id = useId();
  const name = AVATAR_NAME.heron;
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [date, setDate] = useState(defaultDate ?? "");
  const [qty, setQty] = useState("");
  const [pending, setPending] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // another language starts the conversation again, so no text of the other one remains
  const firstLang = useRef(lang);
  useEffect(() => {
    if (firstLang.current === lang) return;
    firstLang.current = lang;
    setMessages([]);
  }, [lang]);

  useEffect(() => {
    listRef.current?.scrollTo?.({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, pending]);

  const send = (built: Built) => {
    if (!built.ok) {
      setMessages((m) => [...m, { role: "error", text: built.error }]);
      return;
    }
    setMessages((m) => [...m, { role: "user", text: built.question }]);
    setInput("");
    setPending(true);
    api.ask(day.asOf, eventKey, day.mode, { question: built.question, ...(built.whatIf ? { what_if: built.whatIf } : {}), lang }).then(
      (answer) => {
        setPending(false);
        setMessages((m) => [...m, { role: "assistant", answer }]);
      },
      (failure: unknown) => {
        setPending(false);
        setMessages((m) => [...m, { role: "error", text: errorText(failure instanceof ApiError ? failure.code : "agent_error", lang, day.asOf) }]);
      },
    );
  };

  const toggle = () => {
    const opening = !open;
    setOpen(opening);
    if (opening) window.setTimeout(() => inputRef.current?.focus(), 250);
  };

  return (
    <>
      <section className={`bf-panel ${open ? "open" : ""}`} aria-label={t.assistantTitle} hidden={!open}>
        <header>
          <span className="bf-avatar">
            <AssistantAvatar kind="heron" size={34} mood={pending ? "thinking" : "idle"} />
          </span>
          <div>
            <strong>{name}</strong>
            <small>{t.assistantTitle}</small>
          </div>
          <button className="bf-icon" title={lang === "en" ? "New conversation" : "Nuova conversazione"} aria-label={lang === "en" ? "New conversation" : "Nuova conversazione"} onClick={() => setMessages([])}>
            <Icon name="reset" size={15} />
          </button>
          <button className="bf-icon" onClick={toggle} aria-label={lang === "en" ? "Close" : "Chiudi"}>
            <Icon name="close" size={16} />
          </button>
        </header>
        <div className="bf-messages" ref={listRef} aria-live="polite" aria-busy={pending} tabIndex={0}>
          {messages.length === 0 && (
            <div className="bf-msg assistant">
              <span className="bf-mini">
                <AssistantAvatar kind="heron" size={22} />
              </span>
              <div className="bf-bubble">{t.assistantFooter}</div>
            </div>
          )}
          {messages.map((m, i) =>
            m.role === "user" ? (
              <div key={i} className="bf-msg user">
                <div className="bf-bubble">{m.text}</div>
              </div>
            ) : (
              <div key={i} className="bf-msg assistant">
                <span className="bf-mini">
                  <AssistantAvatar kind="heron" size={22} />
                </span>
                <div className="bf-bubble">{m.role === "assistant" ? <Answer answer={m.answer} lang={lang} /> : <p role="alert">{m.text}</p>}</div>
              </div>
            ),
          )}
          {pending && (
            <div className="bf-msg assistant">
              <span className="bf-mini">
                <AssistantAvatar kind="heron" size={22} mood="thinking" />
              </span>
              <div className="bf-bubble bf-dots" aria-label={t.asking}>
                <i />
                <i />
                <i />
              </div>
            </div>
          )}
        </div>
        <div className="bf-suggest">
          <button disabled={pending} onClick={() => send(buildQuestion(t.askWhy, lang))}>
            {t.askWhy}
          </button>
          <button disabled={pending} onClick={() => send(buildQuestion(t.askCustomers, lang))}>
            {t.askCustomers}
          </button>
        </div>
        <div className="assistant-whatif bf-whatif">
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
          className="bf-input"
          onSubmit={(e) => {
            e.preventDefault();
            if (!pending) send(buildQuestion(input, lang));
          }}
        >
          <label htmlFor={`${id}-q`} className="sr-only">
            {t.question}
          </label>
          <input id={`${id}-q`} ref={inputRef} value={input} maxLength={QUESTION_MAX} onChange={(e) => setInput(e.target.value)} placeholder={t.placeholder} />
          <button type="submit" disabled={!input.trim() || pending} aria-label={t.ask}>
            <Icon name="send" size={15} />
          </button>
        </form>
      </section>

      <button className={`bf-launcher ${open ? "open" : ""}`} onClick={toggle} aria-expanded={open} aria-label={lang === "en" ? `Open the ${name} assistant` : `Apri l'assistente ${name}`}>
        <AssistantAvatar kind="heron" size={46} mood={pending ? "thinking" : open ? "happy" : "idle"} />
      </button>
    </>
  );
}
