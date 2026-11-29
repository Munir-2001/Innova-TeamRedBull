/**
 * The engine's parts of an opened case, in Iadi's look: the event's facts with "our estimate",
 * the supplier's email (on click, when the server allows it), Cyberplan's proposal beside our
 * estimate, the draft (on click), the decision buttons and the decision log. Moved here from the
 * former EventDetail page (24 Nov 2026); their rules are unchanged.
 */
import { useState } from "react";

import { ApiError, api, type Day, type ErrorCode } from "../api/client";
import type { DecisionsResponse, Descriptions, DraftUse, EmailText, EventDetail as Detail, Lang, PlannerAction, SupplierDraft } from "../api/engine";
import { session } from "../api/session";
import { useLoad, type Load } from "../api/useLoad";
import { describe, fill, fmtDay, fmtNum, fmtPct } from "../format";
import { ui, type UiKey } from "../labels";
import { ByHandMark } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { Est, Loading, errorText } from "../ui/States";

type Common = { lang: Lang; day: Day };

/**
 * The stock reading in the API's own words: the engine's trace line, localised by the agent
 * (value, "our estimate", balance day, negative counted as 0, or why it is unknown). Nothing is
 * computed or worded here. No note = the engine does not read stock: no line, never a zero.
 */
export function stockLine(detail: Detail, lang: Lang): string | null {
  const note = detail.supply?.stock_note ?? detail.impact.summary.stock_note;
  if (!note) return null;
  const index = detail.proposal.trace.findIndex((line) => line.startsWith("stock "));
  return index < 0 ? null : (detail.text.trace[index]?.[lang] ?? null);
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** The PO line, the supplier's date and our estimate of the arrival, the link, the stock line. */
export function EventFacts({ detail, lang, number }: { detail: Detail; lang: Lang; number: string }) {
  const t = ui[lang];
  const { event, arrival } = detail;
  const stock = stockLine(detail, lang);
  const text = describe(event.item, detail.item_descriptions);
  return (
    <section className="detail-section" aria-label={t.summary}>
      <div className="detail-section-title">
        <div>
          <span className="detail-label">
            {number} · {t.summary}
          </span>
          <h2>{[event.po_line.a, event.po_line.s, event.po_line.n, event.po_line.r].filter(Boolean).join(" / ")}</h2>
        </div>
      </div>
      <dl className="email-meta event-facts">
        <Fact label={t.item}>
          {event.item ?? "—"}
          {text && <small data-testid="item-description"> · {text}</small>}
        </Fact>
        <Fact label={t.qty}>{fmtNum(event.qty_used, lang, 2)}</Fact>
        <Fact label={t.originalPromise}>{fmtDay(event.d_original, lang)}</Fact>
        <Fact label={t.newDate}>{fmtDay(event.new_date, lang)}</Fact>
        <Fact label={t.expectedArrival}>
          <span data-testid="arrivals" data-split={arrival.arrivals.length > 1}>
            {arrival.arrivals.map((part) => (
              <span className="arrival-part" key={`${part.on}-${part.qty}`}>
                {fill(t.arrivalPart, { qty: fmtNum(part.qty, lang, 2), date: fmtDay(part.on, lang) })}
              </span>
            ))}
            <Est lang={lang} />
          </span>
        </Fact>
        <Fact label={t.delay}>
          {arrival.delay_days === null ? "—" : fill(t.days, { n: arrival.delay_days })}
          <Est lang={lang} />
        </Fact>
        <Fact label={t.linkConfidence}>
          {t[`conf_${detail.link_confidence}`]} {detail.link_by_hand && <ByHandMark lang={lang} />}
        </Fact>
        {detail.supplier && <Fact label={t.supplierHistory}>{fill(t.supplierHistoryLine, { n: detail.supplier.n_lines, pct: fmtPct(detail.supplier.late_share, lang) })}</Fact>}
        {stock && (
          <Fact label={t.stock}>
            <span data-testid="stock-line">{stock}</span>
          </Fact>
        )}
      </dl>
    </section>
  );
}

type EmailState = { state: "idle" } | { state: "loading" } | { state: "ok"; email: EmailText } | { state: "error"; code: ErrorCode };

/**
 * The supplier's email as received, read-only, asked for on the planner's click only and only
 * when the server says the text may be shown (SHOW_EMAIL_TEXT). It stays on this page: never
 * copied, stored or logged here.
 */
export function EmailBox({ detail, lang, day, number }: Common & { detail: Detail; number: string }) {
  const t = ui[lang];
  const [box, setBox] = useState<EmailState>({ state: "idle" });

  const show = () => {
    setBox({ state: "loading" });
    api.emailText(day.asOf, detail.key, day.mode).then(
      (email) => setBox({ state: "ok", email }),
      (error: unknown) => setBox({ state: "error", code: error instanceof ApiError ? error.code : "agent_error" }),
    );
  };

  return (
    <section className="detail-section" aria-label={t.emailTitle} data-testid="email-box">
      <div className="detail-section-title">
        <div>
          <span className="detail-label">
            {number} · {t.emailTitle}
          </span>
        </div>
        {box.state === "ok" ? (
          <button className="state-action" onClick={() => setBox({ state: "idle" })}>
            {t.hideEmail}
          </button>
        ) : (
          box.state !== "loading" && (
            <button className="state-action" onClick={show}>
              <Icon name="mail" size={14} />
              {t.showEmail}
            </button>
          )
        )}
      </div>
      {box.state === "loading" && <Loading lang={lang} />}
      {box.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(box.code, lang, day.asOf)}
        </p>
      )}
      {box.state === "ok" && (
        <article className="email-message received">
          <div className="email-message-top">
            <span className="direction-label received">
              <Icon name="mail" size={12} />
              {t.emailReadOnly}
            </span>
          </div>
          <pre className="email-text email-body" data-testid="email-text">
            {box.email.body}
          </pre>
        </article>
      )}
    </section>
  );
}

/**
 * Cyberplan's own proposal for the production orders of the event (its move messages known on
 * the day), in its own columns next to our estimate: the two are never mixed into one number.
 */
export function MrpSection({ eventKey, lang, day, descriptions, number }: Common & { eventKey: string; descriptions?: Descriptions; number: string }) {
  const t = ui[lang];
  const mrp = useLoad(`mrp|${eventKey}|${day.asOf}|${day.mode}`, () => api.mrp(day.asOf, eventKey, day.mode));
  return (
    <section className="detail-section" aria-label={t.mrpTitle} data-testid="mrp-section">
      <div className="detail-section-title">
        <div>
          <span className="detail-label">
            {number} · {t.mrpTitle}
          </span>
          <h2>{t.mrpNote}</h2>
        </div>
        {mrp.state === "ok" && (
          <span className="message-count" data-testid="mrp-count">
            {fill(t.mrpCount, { n: mrp.data.with_proposal, total: mrp.data.orders })}
          </span>
        )}
      </div>
      {mrp.state === "loading" && <Loading lang={lang} />}
      {mrp.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(mrp.code, lang, day.asOf)}
        </p>
      )}
      {mrp.state === "ok" &&
        (mrp.data.items.length === 0 ? (
          <p className="inline-alert">{t.mrpNone}</p>
        ) : (
          <table className="customer-lines mrp-table">
            <thead>
              <tr>
                <th scope="col">{t.colProdOrder}</th>
                <th scope="col">
                  {t.colOurEstimate} <Est lang={lang} />
                </th>
                <th scope="col">{t.colMrpDue}</th>
                <th scope="col">{t.colMrpStart}</th>
                <th scope="col">{t.colMrpExported}</th>
              </tr>
            </thead>
            <tbody>
              {mrp.data.items.map((row) => {
                const text = describe(row.prod_item, descriptions);
                return (
                  <tr key={row.prod_code} data-mrp-row>
                    <th scope="row">
                      {row.prod_code} <small>{[row.prod_item, text].filter(Boolean).join(" · ")}</small>
                    </th>
                    <td data-testid="our-estimate">{fmtDay(row.new_completion, lang)}</td>
                    <td data-testid="mrp-due">{fmtDay(row.mrp_due, lang)}</td>
                    <td>{fmtDay(row.mrp_start, lang)}</td>
                    <td>{fmtDay(row.mrp_exported_on, lang)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ))}
    </section>
  );
}

type DraftProps = Common & { detail: Detail; notify: (m: string) => void; canDecide: boolean; onMarkSent: () => void };

/**
 * The supplier draft in Iadi's draft card, asked for on the planner's click only (the call runs
 * the email agent and writes an audit row). It is in the page's language: switching EN / IT asks
 * for a new draft in the other one. The text can be edited here and never leaves the browser:
 * copying it or opening the mail app logs the kind and the language, nothing else. "Mark as sent"
 * records the planner's decision (accept): the tool itself sends nothing.
 */
export function DraftCard(props: DraftProps) {
  const { detail, lang, day } = props;
  const t = ui[lang];
  const [asked, setAsked] = useState(false);
  // nothing is called before the click (the idle key answers null at once)
  const box = useLoad<SupplierDraft | null>(asked ? `draft|${detail.key}|${day.asOf}|${day.mode}|${lang}` : "draft|idle", () =>
    asked ? api.draft(day.asOf, detail.key, day.mode, lang) : Promise.resolve(null),
  );

  if (!asked)
    return (
      <button className="state-action" onClick={() => setAsked(true)}>
        <Icon name="pen" size={14} />
        {t.showDraft}
      </button>
    );
  if (box.state === "loading" || (box.state === "ok" && box.data === null)) return <Loading lang={lang} />;
  if (box.state === "error")
    return (
      <p className="inline-alert" role="alert">
        {errorText(box.code, lang, day.asOf)}
      </p>
    );
  const draft = box.data as SupplierDraft;
  if (!draft.drafted)
    return (
      <p className="inline-alert" role="status">
        {t.draftRefused} {draft.refused_reason}
      </p>
    );
  return <DraftEditor {...props} draft={draft} key={`${draft.language}|${lang}`} />;
}

function DraftEditor({ detail, lang, day, notify, canDecide, onMarkSent, draft }: DraftProps & { draft: SupplierDraft }) {
  const t = ui[lang];
  const en = lang === "en";
  const [subject, setSubject] = useState(draft.subject);
  const [text, setText] = useState(draft.body);
  const [busy, setBusy] = useState(false);

  const use = async (kind: DraftUse) => {
    setBusy(true);
    try {
      if (kind === "draft_copied") await session.copy(`${subject}\n\n${text}`);
      else session.openMail(subject, text);
      await api.draftUse(day.asOf, detail.key, day.mode, { kind, language: draft.language, event_key: detail.event_key });
      notify(kind === "draft_copied" ? t.copied : t.openedMail);
    } catch {
      notify(t.notLogged); // the clipboard or the audit call failed: say so, the draft stays on screen
    } finally {
      setBusy(false);
    }
  };

  const edited = text !== draft.body || subject !== draft.subject;
  return (
    <div className="draft-card editing">
      <div className="draft-head">
        <div>
          <span>{t.draft}</span>
          <strong>{en ? "Edit anything before you send it from your own mailbox" : "Modifica quello che vuoi prima di inviarla dalla tua casella"}</strong>
        </div>
        {edited && <span className="draft-edited">{en ? "Edited" : "Modificata"}</span>}
      </div>
      <label className="draft-subject">
        <span>{t.subject}</span>
        <input value={subject} onChange={(event) => setSubject(event.target.value)} />
      </label>
      <textarea aria-label={t.draftText} value={text} onChange={(event) => setText(event.target.value)} />
      <div className="draft-actions">
        <button disabled={busy} onClick={() => use("draft_copied")}>
          <Icon name="clipboard" size={15} />
          {t.copyDraft}
        </button>
        <button disabled={busy} onClick={() => use("draft_opened")}>
          <Icon name="mail" size={15} />
          {t.openMail}
        </button>
        {edited && (
          <button
            onClick={() => {
              setText(draft.body);
              setSubject(draft.subject);
            }}
          >
            <Icon name="reset" size={15} />
            {en ? "Undo my edits" : "Annulla modifiche"}
          </button>
        )}
        <span>{en ? "Nothing is sent automatically" : "Nulla viene inviato automaticamente"}</span>
        {canDecide && (
          <button className="send-button" onClick={onMarkSent} disabled={!text.trim()} title={en ? "Records your decision (approve); the tool sends nothing" : "Registra la tua decisione (approva); lo strumento non invia nulla"}>
            <Icon name="check" size={15} />
            {en ? "Mark as sent" : "Segna come inviata"}
          </button>
        )}
      </div>
    </div>
  );
}

const ACTIONS: readonly PlannerAction[] = ["accept", "edit", "reject"];

/** Accept, edit or reject the proposal: one audit row per click, so the buttons lock while it is saved. */
export function DecisionBox({ detail, lang, day, notify, onSaved, onChanged }: Common & { detail: Detail; notify: (m: string) => void; onSaved: () => void; onChanged: () => void }) {
  const t = ui[lang];
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorCode | null>(null);

  const decide = (action: PlannerAction) => {
    if (action !== "accept" && !reason.trim()) {
      setError("bad_reason");
      return;
    }
    setPending(true);
    setError(null);
    api.decide(day.asOf, detail.key, day.mode, { planner_action: action, event_key: detail.event_key, reason: reason.trim() }).then(
      () => {
        setPending(false);
        setReason("");
        notify(t.saved);
        onSaved();
      },
      (failure: unknown) => {
        setPending(false);
        setError(failure instanceof ApiError ? failure.code : "agent_error");
      },
    );
  };

  return (
    <div className="decision-box">
      <label className="decision-reason">
        <span>{t.reason}</span>
        <textarea value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)} />
      </label>
      <div className="draft-actions">
        {ACTIONS.map((action) => (
          <button className={action === "reject" ? "reject" : action === "accept" ? "send-button" : ""} disabled={pending} onClick={() => decide(action)} key={action}>
            <Icon name={action === "accept" ? "check" : action === "edit" ? "pen" : "close"} size={15} />
            {pending ? t.saving : t[action === "accept" ? "approve" : action]}
          </button>
        ))}
      </div>
      {error && (
        <p className="inline-alert" role="alert">
          {errorText(error, lang, day.asOf)}{" "}
          {error === "changed" && (
            <button className="state-action" onClick={onChanged}>
              {t.reload}
            </button>
          )}
        </p>
      )}
    </div>
  );
}

/** The append-only decisions of the day on this item, oldest first. */
export function DecisionLog({ decisions, lang, day, onRetry }: { decisions: Load<DecisionsResponse>; lang: Lang; day: Day; onRetry: () => void }) {
  const t = ui[lang];
  return (
    <section className="detail-section" aria-label={t.log}>
      <div className="detail-section-title">
        <div>
          <span className="detail-label">{t.log}</span>
        </div>
      </div>
      {decisions.state === "loading" && <Loading lang={lang} />}
      {decisions.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(decisions.code, lang, day.asOf)}{" "}
          <button className="state-action" onClick={onRetry}>
            {t.retry}
          </button>
        </p>
      )}
      {decisions.state === "ok" &&
        (decisions.data.items.length === 0 ? (
          <p className="inline-alert">{t.logEmpty}</p>
        ) : (
          <ol className="decision-log">
            {decisions.data.items.map((entry) => (
              <li key={entry.id} data-decision>
                <strong>{entry.planner_action in ui[lang] ? ui[lang][entry.planner_action as UiKey] : entry.planner_action}</strong>
                <span>
                  {fmtDay(entry.at, lang)} · {entry.actor}
                  {entry.sim_id ? ` · ${fill(t.simRow, { id: entry.sim_id })}` : ""}
                </span>
                {entry.reason && <p>{entry.reason}</p>}
              </li>
            ))}
          </ol>
        ))}
    </section>
  );
}
