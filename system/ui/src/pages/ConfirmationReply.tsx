/**
 * The suggested reply to one order confirmation, in the delay draft's card (CaseExtras DraftCard):
 * what the server's reply plan asks and why (one line per rule), the draft in the page's language
 * (or the one picked for the supplier), Copy / Open in mail / Mark as sent. Asked for on the planner's click only (the call
 * runs the email agent and writes an audit row). The text can be edited here and never leaves the
 * browser: each use logs its kind and language, nothing else. The tool sends nothing.
 */
import { useState } from "react";

import { api } from "../api/client";
import type { ConfirmationReply, Lang, ReplyUse } from "../api/engine";
import { session } from "../api/session";
import { useLoad } from "../api/useLoad";
import { UrgencyBadge } from "../components/Urgency";
import { fill } from "../format";
import { ui, type UiKey } from "../labels";
import { Icon } from "../ui/Icon";
import { Loading, errorText } from "../ui/States";

type Props = { id: string; asOf: string; lang: Lang; notify: (message: string) => void; canAct: boolean };

const LANGS: Lang[] = ["en", "it"];
/** Each language in its own name, as language pickers write them. */
const LANG_NAME: Record<Lang, string> = { en: "English", it: "Italiano" };
/** The supplier's language (ISO 639-1): by name when the app writes it, else its code. */
const langName = (code: string): string => (code === "en" || code === "it" ? LANG_NAME[code] : code.toUpperCase());

function Editor({ reply, asOf, lang, notify, canAct }: Props & { reply: ConfirmationReply }) {
  const t = ui[lang];
  const en = lang === "en";
  // inline like DraftCard's: the dictionary keeps no label about sending (States.test)
  const markedSent = en ? "Marked as sent" : "Segnata come inviata";
  const draft = reply.draft;
  const [subject, setSubject] = useState(draft?.subject ?? "");
  const [text, setText] = useState(draft?.body ?? "");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  if (!draft) return null;
  if (!draft.drafted)
    return (
      <p className="inline-alert" role="status">
        {t.replyRefused}
      </p>
    );

  const use = async (kind: ReplyUse) => {
    setBusy(true);
    try {
      if (kind === "reply_copied") await session.copy(`${subject}\n\n${text}`);
      else if (kind === "reply_opened") session.openMail(subject, text);
      await api.confirmationReplyUse(asOf, reply.id, { kind, language: draft.language });
      if (kind === "reply_sent") setSent(true);
      notify(kind === "reply_copied" ? t.replyCopied : kind === "reply_opened" ? t.replyOpened : markedSent);
    } catch {
      notify(t.replyNotLogged); // the clipboard or the audit call failed: say so, the reply stays on screen
    } finally {
      setBusy(false);
    }
  };

  const edited = text !== draft.body || subject !== draft.subject;
  return (
    <div className="draft-card editing" data-testid="reply-draft">
      <div className="draft-head">
        <div>
          <span>{t.replyShow}</span>
          <strong>{en ? "Edit anything before you send it from your own mailbox" : "Modifica quello che vuoi prima di inviarla dalla tua casella"}</strong>
        </div>
        {edited && <span className="draft-edited">{lang === "en" ? "Edited" : "Modificata"}</span>}
      </div>
      <label className="draft-subject">
        <span>{t.subject}</span>
        <input value={subject} onChange={(event) => setSubject(event.target.value)} />
      </label>
      <textarea aria-label={t.draftText} value={text} onChange={(event) => setText(event.target.value)} />
      {draft.source === "template" && <p className="reply-note">{t.replyTemplate}</p>}
      {canAct && (
        <div className="draft-actions">
          <button disabled={busy} onClick={() => use("reply_copied")}>
            <Icon name="clipboard" size={15} />
            {t.replyCopy}
          </button>
          <button disabled={busy} onClick={() => use("reply_opened")}>
            <Icon name="mail" size={15} />
            {t.openMail}
          </button>
          <span>{en ? "Nothing is sent automatically" : "Nulla viene inviato automaticamente"}</span>
          <button
            className="send-button"
            disabled={busy || sent || !text.trim()}
            title={en ? "Records that you sent it from your own mailbox; the tool sends nothing" : "Registra che l’hai inviata dalla tua casella; lo strumento non invia nulla"}
            onClick={() => use("reply_sent")}
          >
            <Icon name="check" size={15} />
            {sent ? markedSent : en ? "Mark as sent" : "Segna come inviata"}
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * The plan and the draft of one confirmation. The reply is in the page's language, and follows it
 * when the planner switches EN / IT; "Reply language" asks for it in the other one (the
 * supplier's) until the page's language changes again. Each language is a new draft.
 */
export function ReplyPanel(props: Props) {
  const { id, asOf, lang } = props;
  const t = ui[lang];
  const [picked, setPicked] = useState<{ page: Lang; reply: Lang } | null>(null);
  // a pick is dropped as soon as the page language changes (state reset during render)
  if (picked && picked.page !== lang) setPicked(null);
  const replyLang = picked?.page === lang ? picked.reply : lang;
  const reply = useLoad(`reply|${id}|${asOf}|${replyLang}`, () => api.confirmationReply(asOf, id, replyLang));

  if (reply.state === "loading") return <Loading lang={lang} />;
  if (reply.state === "error")
    return (
      <p className="inline-alert" role="alert">
        {errorText(reply.code, lang, asOf)}
      </p>
    );
  const { plan, language, supplier_language } = reply.data;
  if (!plan.replyable)
    return (
      <p className="inline-alert" role="status" data-testid="reply-nothing">
        {t[`replyNothing_${plan.not_replyable === "matched" ? "matched" : "not_compared"}`]}
      </p>
    );
  return (
    <section className="reply-panel" aria-label={t.replyShow} data-testid="reply-panel">
      <div className="reply-plan">
        <div className="reply-plan-head">
          <span className="detail-label">{t.replyWhy}</span>
          <UrgencyBadge level={plan.urgency.toLowerCase() as "high" | "medium" | "low"} lang={lang} />
          <span className="reply-asks">{[...new Set(plan.asks.map((a) => t[`ask_${a.ask}` as UiKey]))].join(" · ")}</span>
          <span className="reply-lang-pick">
            <span aria-hidden="true">{t.replyLanguage}:</span>
            <span className="reply-lang" role="group" aria-label={t.replyLanguage}>
              {LANGS.map((l) => (
                <button key={l} className={l === language ? "active" : ""} aria-pressed={l === language} onClick={() => setPicked({ page: lang, reply: l })}>
                  {LANG_NAME[l]}
                </button>
              ))}
            </span>
            {supplier_language && <small data-testid="supplier-language">{fill(t.replySupplierLanguage, { lang: langName(supplier_language) })}</small>}
          </span>
        </div>
        <ul className="reply-why">
          {plan.why.map((w, i) => (
            <li key={`${w.rule}-${i}`} data-rule={w.rule}>
              {w[lang]}
            </li>
          ))}
        </ul>
      </div>
      <Editor {...props} reply={reply.data} key={`${reply.data.id}|${language}`} />
    </section>
  );
}
