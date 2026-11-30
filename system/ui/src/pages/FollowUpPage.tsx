// Supplier follow-up: Iadi's page (inbox tabs on the left, the case opened beside it) on the
// engine's day. A case is one item of the day (a supplier's delay email, or a line the risk model
// flags); its tab comes from the append-only decision log (src/api/adapt.ts `statusOf`). Opening a
// case is the route `#/events/<key>`. Nothing is ever sent: "Mark as sent" and "Mark as resolved"
// only record the planner's decision (accept / reject) in the audit log.
import { useEffect, useMemo, useRef, useState } from "react";

import { caseFromDetail } from "../api/adapt";
import * as api from "../api/client";
import type { CaseStatus, Lang, Priority, SupplierCase } from "../api/types";
import type { PlannerAction } from "../api/engine";
import { useLoad } from "../api/useLoad";
import { emailIdOfEventKey, useNewEmails } from "../api/useNewEmails";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Assistant } from "../components/Assistant";
import { ImpactChain, UrgencyReason } from "../components/Impact";
import { UrgencyBadge, UrgencyLegend, UrgencyPath } from "../components/Urgency";
import { fill, fmtDay, fmtNum } from "../format";
import { PRIORITY_LABEL, ui } from "../i18n";
import { ui as labels } from "../labels";
import { tx } from "../lib/text";
import { formatRoute } from "../route";
import { actionKey, flagsOf } from "../api/uncertainty";
import { ByHandMark, PromiseBadge, SourceBadge, UncertainMark } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { NewMark } from "../ui/NewMark";
import { ErrorState, Est, Loading, errorText } from "../ui/States";
import { DecisionBox, DecisionLog, DraftCard, EmailBox, EventFacts, MrpSection } from "./CaseExtras";
import type { PageProps } from "./props";

/** Links drawn at once; a common part can feed hundreds of orders. */
const LINKS_STEP = 100;
const STATUSES: CaseStatus[] = ["todo", "waiting", "resolved"];

export function PriorityBadge({ priority, lang }: { priority: Priority; lang: Lang }) {
  return <UrgencyBadge level={priority} lang={lang} priority />;
}

export function FollowUpPage({ me, lang, asOf, mode, route, notify, onCountChange }: PageProps & { onCountChange: (n: number) => void }) {
  const t = ui[lang];
  const L = labels[lang];
  const en = lang === "en";
  const day = useMemo(() => ({ asOf, mode }), [asOf, mode]);
  const cases = useLoad(`cases|${asOf}|${mode}`, () => api.listCases(day));
  const isNew = useNewEmails("today", asOf);
  const [chosenStatus, setChosenStatus] = useState<CaseStatus | null>(null);
  const [search, setSearch] = useState("");
  const selectedId = route.page === "event" ? (route.key ?? null) : null;
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const list = useMemo(() => (cases.state === "ok" ? cases.data : []), [cases]);
  const selected = list.find((c) => c.id === selectedId) ?? null;

  useEffect(() => {
    if (cases.state === "ok") onCountChange(cases.data.filter((c) => c.status === "todo").length);
  }, [cases, onCountChange]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter((c) => JSON.stringify([c.supplier, c.title, c.action, c.live?.order_code, c.live?.item, c.live?.description]).toLowerCase().includes(q));
  }, [list, search]);

  // the opened case's tab, else the first tab with something in it
  const activeStatus: CaseStatus = chosenStatus ?? selected?.status ?? STATUSES.find((s) => list.some((c) => c.status === s)) ?? "todo";

  const searchRef = useRef<HTMLInputElement>(null);
  const isMac = typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const hrefOf = (id: string | null) => formatRoute(id ? { page: "event", key: id, asOf: route.asOf, mode } : { page: "today", asOf: route.asOf, mode });

  const onDecided = (status: CaseStatus) => {
    setChosenStatus(status);
    cases.reload();
  };

  return (
    <>
      <section className="welcome">
        <div>
          <span className="page-kicker">{t.subtitle}</span>
          <h1 className="welcome-title">
            {fill(t.welcome, { name: me.name.split(" ")[0] || me.name })}
            <span className="welcome-butterfly" aria-hidden="true">
              <img src="/ui/innova-logo-transparent.png" alt="" />
            </span>
          </h1>
          <p>{L.description}</p>
        </div>
        <div className="sync-state">
          <i />
          <span>
            {me.synthetic ? (en ? "Generated test data" : "Dati di test generati") : en ? "Live data" : "Dati live"}
            <small>
              {en ? "Day" : "Giorno"}: {fmtDay(asOf, lang)}
            </small>
          </span>
        </div>
      </section>

      <UrgencyLegend lang={lang} priority />

      <div className="supplier-search">
        <Icon name="search" />
        <input
          ref={searchRef}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setSearch("");
              e.currentTarget.blur();
            }
          }}
          placeholder={t.search}
          aria-label={t.search}
          aria-keyshortcuts={isMac ? "Meta+K" : "Control+K"}
        />
        {search ? (
          <button className="search-clear" onClick={() => setSearch("")} aria-label={en ? "Clear search" : "Cancella ricerca"}>
            <Icon name="close" size={14} />
          </button>
        ) : (
          <kbd title={en ? "Jump to search" : "Vai alla ricerca"}>{isMac ? "⌘ K" : "Ctrl K"}</kbd>
        )}
      </div>

      {cases.state === "loading" && <Loading lang={lang} />}
      {cases.state === "error" && <ErrorState code={cases.code} lang={lang} lastDay={lastDay} route={route} onRetry={cases.reload} />}
      {cases.state === "ok" && list.length === 0 && (
        <div className="board-empty" data-testid="empty-day">
          <Icon name="check" />
          <span>{fill(L.emptyDay, { date: fmtDay(asOf, lang) })}</span>
          {lastDay !== asOf && (
            <a className="state-action" href={formatRoute({ ...route, page: "today", key: undefined, asOf: lastDay })}>
              {fill(L.goToDay, { date: fmtDay(lastDay, lang) })}
            </a>
          )}
        </div>
      )}
      {cases.state === "ok" && list.length > 0 && (
        <div className={`followup-layout ${selected ? "has-detail" : ""}`}>
          <section className="inbox-workspace">
            <div className="inbox-tabs" role="tablist" aria-label={en ? "Case status" : "Stato dei casi"}>
              {STATUSES.map((status) => (
                <button className={activeStatus === status ? "active" : ""} onClick={() => setChosenStatus(status)} role="tab" aria-selected={activeStatus === status} key={status}>
                  {t[status]}
                  <span>{filtered.filter((c) => c.status === status).length}</span>
                </button>
              ))}
            </div>
            <div className="inbox-list-head">
              <div>
                <strong>
                  {activeStatus === "todo"
                    ? en
                      ? "Needs your decision"
                      : "Richiede una decisione"
                    : activeStatus === "waiting"
                      ? en
                        ? "You acted: the supplier's answer comes as a new email"
                        : "Hai agito: la risposta del fornitore arriva come nuova email"
                      : en
                        ? "Closed today"
                        : "Chiusi oggi"}
                </strong>
                <span data-testid="shown-count">{fill(L.items, { n: filtered.filter((c) => c.status === activeStatus).length })}</span>
              </div>
              <small>{L.priorityOrder}</small>
            </div>
            <div className="tabbed-case-list" role="tabpanel" aria-label={t[activeStatus]}>
              {filtered
                .filter((c) => c.status === activeStatus)
                .map((item) => {
                  const isOpen = selectedId === item.id;
                  const live = item.live;
                  return (
                    <a className={`tabbed-case-row ${isOpen ? "open" : ""}`} key={item.id} href={hrefOf(isOpen ? null : item.id)} data-row={item.id} aria-current={isOpen ? "true" : undefined}>
                      <span className="supplier-avatar" aria-hidden="true">
                        {live ? <Icon name={live.source === "predicted" ? "spark" : "mail"} size={15} /> : item.initials}
                      </span>
                      <span className="tabbed-case-supplier">
                        <strong>{item.supplier}</strong>
                        <small>{live ? [live.order_code, live.item, live.description].filter(Boolean).join(" · ") : ""}</small>
                      </span>
                      <span className="tabbed-case-summary">
                        <strong>{item.title[lang]}</strong>
                        <small>
                          {[item.action[lang], live && fill(L.customerLinesLate, { n: live.customer_lines_hit }), live && fill(L.prodOrdersHit, { n: live.prod_orders_hit })].filter(Boolean).join(" · ")}
                        </small>
                        {live && (
                          <span className="row-marks">
                            {isNew(emailIdOfEventKey(live.event_key)) && <NewMark lang={lang} />}
                            <SourceBadge source={live.source} lang={lang} />
                            <PromiseBadge promise={live.promise} lang={lang} />
                            {live.estimated && <Est lang={lang} />}
                            {live.link_by_hand && <ByHandMark lang={lang} />}
                            <UncertainMark flags={live.uncertainty} lang={lang} />
                          </span>
                        )}
                      </span>
                      <PriorityBadge priority={item.priority} lang={lang} />
                      <span className="open-control">
                        {isOpen ? t.close : t.open}
                        <Icon name={isOpen ? "close" : "arrow"} size={14} />
                      </span>
                    </a>
                  );
                })}
              {!filtered.some((c) => c.status === activeStatus) && (
                <div className="board-empty">
                  <Icon name="check" />
                  <span>{en ? "Nothing here" : "Nessun elemento"}</span>
                </div>
              )}
            </div>
          </section>

          {selected && (
            <div id="case-detail" className="expandable-detail">
              <CaseDetail key={`${selected.id}|${asOf}|${mode}`} base={selected} {...{ me, lang, asOf, mode, route, notify }} onDecided={onDecided} closeHref={hrefOf(null)} />
            </div>
          )}
        </div>
      )}
      {cases.state === "ok" && selectedId && !selected && (
        <ErrorState code="not_found" lang={lang} lastDay={lastDay} route={route} onRetry={cases.reload} />
      )}
    </>
  );
}

type Asking = { action: PlannerAction; title: string } | null;

function CaseDetail({ base, me, lang, asOf, mode, route, notify, onDecided, closeHref }: PageProps & { base: SupplierCase; onDecided: (s: CaseStatus) => void; closeHref: string }) {
  const t = ui[lang];
  const L = labels[lang];
  const en = lang === "en";
  const day = useMemo(() => ({ asOf, mode }), [asOf, mode]);
  const key = base.id;
  const parts = useLoad(`case|${key}|${asOf}|${mode}`, () => Promise.all([api.api.event(asOf, key, mode), api.api.links(asOf, key, mode)]));
  const decisions = useLoad(`decisions|${key}|${asOf}`, () => api.api.decisions(asOf, key));
  const [shown, setShown] = useState(LINKS_STEP);
  const [asking, setAsking] = useState<Asking>(null);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<api.ErrorCode | null>(null);
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const canAct = me.capabilities.includes("act_on_events");

  const item = useMemo(() => (parts.state === "ok" ? caseFromDetail(base, parts.data[0], parts.data[1], shown) : null), [parts, base, shown]);

  if (parts.state === "loading") return <Loading lang={lang} />;
  if (parts.state === "error") return <ErrorState code={parts.code} lang={lang} lastDay={lastDay} route={route} onRetry={parts.reload} />;
  if (!item?.live?.detail || !item.live.links) return null;

  const detail = item.live.detail;
  const links = item.live.links;
  const { proposal } = detail;
  const status = base.status;
  const steps = item.urgency_history.map((h) => h.priority);
  const total = links.total || links.items.length;
  const linesTotal = links.customer_lines_total ?? item.analysis.customers.length;
  const linesLate = links.customer_lines_late ?? detail.impact.summary.customer_lines_hit;
  const descriptions = { ...(detail.item_descriptions ?? {}), ...(links.item_descriptions ?? {}) };
  let n = 0;
  const num = () => String(++n).padStart(2, "0");

  const reloadAll = () => {
    parts.reload();
    decisions.reload();
  };

  /** One audit row; the tab follows the log. Nothing is sent. */
  const record = (action: PlannerAction, why: string, message: string) => {
    setPending(true);
    setError(null);
    api.api.decide(asOf, key, mode, { planner_action: action, event_key: detail.event_key, reason: why.trim() }).then(
      () => {
        setPending(false);
        setAsking(null);
        setReason("");
        notify(message);
        decisions.reload();
        onDecided(action === "reject" || proposal.action === "accept" ? "resolved" : "waiting");
      },
      (failure: unknown) => {
        setPending(false);
        setError(failure instanceof api.ApiError ? failure.code : "agent_error");
      },
    );
  };

  const uncertainty = flagsOf(detail.impact.summary.uncertainty);
  const markSent = () => record("accept", "", en ? "Decision recorded (approve) · moved to Waiting. Nothing was sent by the tool." : "Decisione registrata (approva) · spostata in In attesa. Lo strumento non ha inviato nulla.");
  const askResolve = () =>
    setAsking({
      action: "reject",
      title: item.priority === "low" ? (en ? "Close this case without sending?" : "Chiudere il caso senza inviare?") : en ? `Resolve ${item.priority === "high" ? "an Urgent" : "a Medium"} case?` : `Chiudere un caso ${item.priority === "high" ? "Urgente" : "di urgenza Media"}?`,
    });

  return (
    <div className="case-detail">
      <a className="detail-close" href={closeHref}>
        <Icon name="close" size={17} />
        {t.close}
      </a>
      <header className="detail-hero">
        <div className="detail-supplier">
          <span aria-hidden="true">
            <Icon name={detail.source === "predicted" ? "spark" : "mail"} />
          </span>
          <div>
            <small>{t.followup}</small>
            <h1>{detail.event.po_supplier}</h1>
          </div>
        </div>
        <div className="detail-hero-status">
          <SourceBadge source={detail.source} lang={lang} />
          <PromiseBadge promise={detail.promise} lang={lang} />
          {detail.link_by_hand && <ByHandMark lang={lang} />}
          <UncertainMark flags={uncertainty} lang={lang} />
          <span>{status === "resolved" ? t.resolved : t.status}</span>
          <PriorityBadge priority={item.priority} lang={lang} />
        </div>
      </header>

      <div className="fu-actionbar">
        {item.risk_id && (
          <a className="fu-risk-link" href={formatRoute({ page: "orders", asOf: route.asOf, mode })}>
            <Icon name="package" size={15} />
            <span>
              <strong>{en ? "See this delay in Orders at risk" : "Vedi questo ritardo in Ordini a rischio"}</strong>
              <small>{en ? "Every item of the day, by the engine's priority" : "Tutti gli elementi del giorno, per priorità del motore"}</small>
            </span>
            <Icon name="arrow" size={14} />
          </a>
        )}
        {canAct && status === "todo" &&
          (proposal.action === "accept" ? (
            <button className="fu-resolve low ready" disabled={pending} onClick={() => record("accept", "", L.saved)}>
              <Icon name="check" size={15} />
              {uncertainty.length > 0 ? L.acceptCheckButton : L.noImpactButton}
            </button>
          ) : (
            <button className={`fu-resolve ${item.priority}`} disabled={pending} onClick={askResolve}>
              <Icon name="check" size={15} />
              {en ? "Mark as resolved" : "Segna come risolto"}
            </button>
          ))}
      </div>

      {status === "resolved" && (
        <section className="resolved-summary">
          <span>
            <Icon name="check" size={22} />
          </span>
          <div>
            <small>{t.resolved}</small>
            <h2>{item.title[lang]}</h2>
            <p>{en ? "Closed by a decision of the day (see the decision log)." : "Chiuso da una decisione del giorno (vedi il registro decisioni)."}</p>
          </div>
        </section>
      )}

      <div className="status-why-grid">
        <section>
          <span className="detail-label">
            {num()} · {en ? "Urgency" : "Urgenza"}
          </span>
          <div className="status-value">
            <UrgencyPath steps={steps} lang={lang} priority />
            <strong>{L[actionKey(proposal.action, uncertainty)]}</strong>
          </div>
        </section>
        <section>
          <span className="detail-label">
            {num()} · {t.why}
          </span>
          <p>{item.why[lang]}</p>
        </section>
      </div>

      {item.reliability && (
        <section className="fu-reliability">
          <span className="fu-rel-icon">
            <Icon name="shield" size={18} />
          </span>
          <div>
            <small>{en ? "Supplier track record · received lines up to this day" : "Storico del fornitore · righe ricevute fino a questo giorno"}</small>
            <strong>{tx(item.reliability.verdict, lang)}</strong>
            <div className="fu-rel-stats">
              {item.reliability.on_time_pct !== null && (
                <span>
                  <b>{item.reliability.on_time_pct}%</b> {en ? "within 7 days of the promise" : "entro 7 giorni dalla promessa"}
                </span>
              )}
              {item.reliability.lines !== undefined && (
                <span>
                  <b>{item.reliability.lines}</b> {en ? "received lines" : "righe ricevute"}
                </span>
              )}
              {item.reliability.p80_reslip_days != null && (
                <span>
                  {en ? "Usual re-slip (p80)" : "Ri-slittamento tipico (p80)"}: <b>{fill(L.days, { n: fmtNum(item.reliability.p80_reslip_days, lang) })}</b>
                </span>
              )}
            </div>
          </div>
        </section>
      )}

      <EventFacts detail={detail} lang={lang} number={num()} />

      {me.show_email_text && detail.source === "announced" && <EmailBox detail={detail} lang={lang} day={day} number={num()} key={detail.event_key} />}

      <section className="detail-section" aria-label={L.impact}>
        <div className="detail-section-title">
          <div>
            <span className="detail-label">
              {num()} · {t.impact}
            </span>
            <h2>{en ? "Supplier delay → production orders → customer orders" : "Ritardo fornitore → ordini di produzione → ordini cliente"}</h2>
          </div>
          <span className="message-count" data-testid="impact-counts">
            {fill(L.prodOrdersHit, { n: detail.impact.summary.prod_orders_hit })} · {fill(L.customerLinesLate, { n: detail.impact.summary.customer_lines_hit })}
            <Est lang={lang} />
          </span>
        </div>
        {(detail.impact.summary.already_short_demands ?? 0) > 0 && (
          <p className="links-count" data-testid="already-short">
            {fill(L.alreadyShort, {
              n: detail.impact.summary.already_short_demands ?? 0,
              qty: fmtNum(detail.impact.summary.already_short_qty ?? 0, lang, 2),
            })}
            <Est lang={lang} />
          </p>
        )}
        {links.items.length === 0 ? (
          <div className="board-empty">
            <Icon name="check" />
            <span>{L.nothing}</span>
          </div>
        ) : (
          <ImpactChain analysis={item.analysis} lang={lang} supplier={detail.event.po_supplier} label={L.impactTitle} />
        )}
        <p className="links-count" data-testid="links-count">
          {fill(L.linksShown, { n: Math.min(shown, links.items.length), total })}{" "}
          {links.items.length > shown && (
            <button className="state-action" onClick={() => setShown(shown + LINKS_STEP)}>
              {L.showMore}
            </button>
          )}
        </p>
        {item.analysis.customers.length > 0 && (
          <p className="links-count" data-testid="customer-lines-caption">
            {L.customerLines} · {fill(L.customerLinesCount, { late: linesLate, total: linesTotal })}
            {item.analysis.customers.length < linesTotal && <> · {fill(L.customerLinesShown, { n: item.analysis.customers.length, total: linesTotal })}</>}
          </p>
        )}
        <UrgencyReason text={item.analysis.urgency_reason} lang={lang} />
      </section>

      <MrpSection eventKey={key} lang={lang} day={day} descriptions={descriptions} number={num()} />

      <section className="detail-section suggested-section" aria-label={L.proposal}>
        <div className="detail-section-title">
          <div>
            <span className="detail-label">
              {num()} · {en ? "Recommended action" : "Azione consigliata"}
            </span>
            <h2>{L[actionKey(proposal.action, uncertainty)]}</h2>
          </div>
        </div>
        <div className="action-recommendation">
          <span className="recommendation-icon">
            <Icon name="spark" />
          </span>
          <div>
            <strong>{en ? "Why this makes sense" : "Perché ha senso"}</strong>
            {proposal.action === "accept" && detail.impact.summary.accept_until && (
              <p data-testid="accept-until">
                {fill(L.acceptUntil, { date: fmtDay(detail.impact.summary.accept_until, lang) })}
                <Est lang={lang} />
              </p>
            )}
            {proposal.partial_qty !== null && proposal.partial_by !== null && (
              <p>
                {fill(L.partial, { qty: fmtNum(proposal.partial_qty, lang, 2), date: fmtDay(proposal.partial_by, lang) })}
                <Est lang={lang} />
              </p>
            )}
            <ul className="trace-list">
              {detail.text.trace.map((line, index) => (
                <li key={index}>{line[lang]}</li>
              ))}
            </ul>
          </div>
        </div>
        <p className="nothing-sent" data-testid="nothing-sent">
          {L.nothingSent}
        </p>
        {detail.link_by_hand ? (
          <p className="inline-alert" data-testid="no-draft">
            <ByHandMark lang={lang} /> {L.noDraftByHand}
          </p>
        ) : (
          canAct && <DraftCard detail={detail} lang={lang} day={day} notify={notify} canDecide={status === "todo"} onMarkSent={markSent} key={detail.event_key} />
        )}
        {status === "waiting" && (
          <section className="fu-change-mind">
            <Icon name="reset" size={16} />
            <p>
              {en
                ? "You acted on this delay today. The supplier's answer comes as a new email, which the engine reads as a new item. Settled another way? Record another decision below."
                : "Hai agito su questo ritardo oggi. La risposta del fornitore arriva come nuova email, che il motore legge come nuovo elemento. Risolto in un altro modo? Registra un'altra decisione qui sotto."}
            </p>
          </section>
        )}
        {canAct ? (
          <DecisionBox detail={detail} lang={lang} day={day} notify={notify} onSaved={() => { decisions.reload(); onDecided(status); }} onChanged={reloadAll} />
        ) : (
          <p className="inline-alert">{L.noRight}</p>
        )}
        {error && (
          <p className="inline-alert" role="alert">
            {errorText(error, lang, asOf)}
          </p>
        )}
      </section>

      <DecisionLog decisions={decisions} lang={lang} day={day} onRetry={decisions.reload} />

      <p className="fu-updated">
        {en ? "Day" : "Giorno"}: {fmtDay(asOf, lang)}
      </p>

      <Assistant eventKey={key} day={day} lang={lang} defaultDate={detail.arrival.arrivals.at(-1)?.on ?? detail.event.new_date} />

      {asking && (
        <ConfirmDialog
          title={asking.title}
          confirmLabel={pending ? L.saving : en ? "Yes, close it" : "Sì, chiudi"}
          cancelLabel={en ? "Keep it open" : "Lascia aperto"}
          onConfirm={() => {
            if (!reason.trim()) setError("bad_reason");
            else record("reject", reason, en ? "Decision recorded (reject) · moved to Resolved. Nothing was sent." : "Decisione registrata (rifiuta) · spostata in Risolti. Nulla è stato inviato.");
          }}
          onCancel={() => {
            setAsking(null);
            setError(null);
          }}
        >
          <p>
            {en ? (
              <>
                <b>{item.supplier}</b> is marked <b>{PRIORITY_LABEL[item.priority].en}</b>. Closing it records a decision (reject the proposal) in the log; nothing is sent.
              </>
            ) : (
              <>
                <b>{item.supplier}</b> è <b>{PRIORITY_LABEL[item.priority].it}</b>. Chiuderlo registra una decisione (rifiuta la proposta) nel registro; nulla viene inviato.
              </>
            )}
          </p>
          {item.priority !== "low" && !!item.open_risks?.length && (
            <div className="cd-risk">
              <Icon name="alert" size={14} />
              <span>
                {en ? "Customer lines still late: " : "Righe cliente ancora in ritardo: "}
                <b>{fill(L.customerLinesCount, { late: linesLate, total: linesTotal })}</b>
              </span>
            </div>
          )}
          <label className="decision-reason">
            <span>{L.reason}</span>
            <textarea value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)} />
          </label>
          {error && (
            <p className="inline-alert" role="alert">
              {errorText(error, lang, asOf)}
            </p>
          )}
        </ConfirmDialog>
      )}
    </div>
  );
}
