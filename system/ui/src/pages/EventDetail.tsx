import { useState } from "react";

import { ApiError, api, type ErrorCode } from "../api/client";
import { session } from "../api/session";
import type { Descriptions, DraftUse, EmailText, EventDetail as Detail, ImpactLink, Lang, PlannerAction, SupplierDraft } from "../api/types";
import { useLoad } from "../api/useLoad";
import { describe, fill, fmtDay, fmtNum, fmtPct } from "../format";
import { ui, type UiKey } from "../i18n";
import { formatRoute } from "../route";
import { ByHandMark, SourceBadge, UrgencyBadge } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { ErrorState, Est, Loading, errorText } from "../ui/States";
import { AssistantPanel } from "./Assistant";
import type { PageProps } from "./props";

/** Links drawn at once; a common part can feed hundreds of orders. */
const LINKS_STEP = 100;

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

/** A link is late by the engine's one rule: hit, and a negative customer margin. */
const isLate = (link: ImpactLink): boolean => link.hit && (link.customer_slack ?? 0) < 0;

type CustomerLine = { id: string; customer: string | null; due: string | null; slack: number | null; late: boolean };

/** One row per customer line of the links (the tightest margin of its links). */
export function customerLines(links: ImpactLink[]): CustomerLine[] {
  const lines = new Map<string, CustomerLine>();
  for (const link of links) {
    if (link.cn === null) continue;
    const id = `${link.ca ?? ""}/${link.cn}/${link.cr ?? ""}`;
    const seen = lines.get(id);
    const slack = seen?.slack == null ? link.customer_slack : link.customer_slack == null ? seen.slack : Math.min(seen.slack, link.customer_slack);
    lines.set(id, { id, customer: link.customer, due: link.customer_due, slack, late: (seen?.late ?? false) || isLate(link) });
  }
  return [...lines.values()].sort((a, b) => Number(b.late) - Number(a.late) || (a.slack ?? Infinity) - (b.slack ?? Infinity));
}

function LinkPath({ link, lang, descriptions }: { link: ImpactLink; lang: Lang; descriptions?: Descriptions }) {
  const t = ui[lang];
  const late = isLate(link);
  const needText = describe(link.need_item, descriptions);
  const prodText = describe(link.prod_item, descriptions);
  return (
    <li className="impact-path" data-link data-late={late}>
      <div className="impact-node shipment-node">
        <span className="node-icon" aria-hidden="true">
          <Icon name="truck" />
        </span>
        <div>
          <small>{t.component}</small>
          <strong>{link.need_item ?? "—"}</strong>
          {needText && <span data-testid="item-description">{needText}</span>}
          <span>
            {t.need} {fmtDay(link.need_date, lang)} → {t.cover} {fmtDay(link.cover_new, lang)}
            <Est lang={lang} />
          </span>
          <span className="link-badges">
            <i>{t[`demand_${link.demand_source}`]}</i>
            {link.confidence && <i>{t[`conf_${link.confidence}`]}</i>}
          </span>
        </div>
        <b className={link.hit ? "late" : "safe"}>{link.hit ? `+${fill(t.days, { n: link.delay_days })}` : t.notHit}</b>
      </div>
      <div className="cascade-line" />
      <div className="impact-node product-node">
        <span className="node-icon" aria-hidden="true">
          <Icon name="heatpump" />
        </span>
        <div>
          <small>{t.production}</small>
          <strong>{link.prod_code ?? "—"}</strong>
          <span>{prodText ? `${link.prod_item} · ${prodText}` : (link.prod_item ?? "—")}</span>
          <span>
            {t.plannedEnd} {fmtDay(link.d_plan_end, lang)} → {t.newCompletion} {fmtDay(link.new_completion, lang)}
            <Est lang={lang} />
          </span>
        </div>
      </div>
      <div className="cascade-line" />
      <div className="impact-node customer-node">
        <span className="node-icon" aria-hidden="true">
          <Icon name="user" />
        </span>
        <div>
          <small>{t.customer}</small>
          {link.cn === null ? (
            <strong>{t.noCustomer}</strong>
          ) : (
            <>
              <strong>{link.customer ?? "—"}</strong>
              <span>
                {t.due} {fmtDay(link.customer_due, lang)}
                {link.customer_slack !== null && (
                  <>
                    {" · "}
                    {fill(t.slack, { n: fmtNum(link.customer_slack, lang) })}
                    <Est lang={lang} />
                  </>
                )}
              </span>
            </>
          )}
          {link.customer_link_source && (
            <span className="link-badges">
              <i>{t[`link_${link.customer_link_source}`]}</i>
            </span>
          )}
        </div>
        {link.cn !== null && (
          <span className={`outcome ${late ? "late" : "safe"}`}>
            <Icon name={late ? "clock" : "check"} size={13} />
            {late ? t.late : t.safe}
          </span>
        )}
      </div>
    </li>
  );
}

type EmailState = { state: "idle" } | { state: "loading" } | { state: "ok"; email: EmailText } | { state: "error"; code: ErrorCode };

/**
 * The supplier's email as received, read-only, asked for on the planner's click only and only
 * when the server says the text may be shown (SHOW_EMAIL_TEXT). It stays on this page: never
 * copied, stored or logged here.
 */
function EmailBox({ detail, lang, asOf, mode }: { detail: Detail } & Pick<PageProps, "lang" | "asOf" | "mode">) {
  const t = ui[lang];
  const [box, setBox] = useState<EmailState>({ state: "idle" });

  const show = () => {
    setBox({ state: "loading" });
    api.emailText(asOf, detail.key, mode).then(
      (email) => setBox({ state: "ok", email }),
      (error: unknown) => setBox({ state: "error", code: error instanceof ApiError ? error.code : "agent_error" }),
    );
  };

  return (
    <section className="detail-section" aria-label={t.emailTitle} data-testid="email-box">
      <div className="detail-section-title">
        <div>
          <span className="detail-label">{t.emailTitle}</span>
        </div>
        {box.state === "ok" ? (
          <button className="state-action" onClick={() => setBox({ state: "idle" })}>
            {t.hideEmail}
          </button>
        ) : (
          box.state !== "loading" && (
            <button className="state-action" onClick={show}>
              {t.showEmail}
            </button>
          )
        )}
      </div>
      {box.state === "loading" && <Loading lang={lang} />}
      {box.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(box.code, lang, asOf)}
        </p>
      )}
      {box.state === "ok" && (
        <>
          <p className="links-count">{t.emailReadOnly}</p>
          <pre className="email-text" data-testid="email-text">
            {box.email.body}
          </pre>
        </>
      )}
    </section>
  );
}

/**
 * Cyberplan's own proposal for the production orders of the event (its move messages known on
 * the day), in its own columns next to our estimate: the two are never mixed into one number.
 */
function MrpSection({ eventKey, lang, asOf, mode, descriptions }: { eventKey: string; descriptions?: Descriptions } & Pick<PageProps, "lang" | "asOf" | "mode">) {
  const t = ui[lang];
  const mrp = useLoad(`mrp|${eventKey}|${asOf}|${mode}`, () => api.mrp(asOf, eventKey, mode));
  return (
    <section className="detail-section" aria-label={t.mrpTitle} data-testid="mrp-section">
      <div className="detail-section-title">
        <div>
          <span className="detail-label">{t.mrpTitle}</span>
        </div>
        {mrp.state === "ok" && (
          <span className="message-count" data-testid="mrp-count">
            {fill(t.mrpCount, { n: mrp.data.with_proposal, total: mrp.data.orders })}
          </span>
        )}
      </div>
      <p className="links-count">{t.mrpNote}</p>
      {mrp.state === "loading" && <Loading lang={lang} />}
      {mrp.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(mrp.code, lang, asOf)}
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

type DraftState = { state: "idle" } | { state: "loading" } | { state: "ok"; draft: SupplierDraft } | { state: "error"; code: ErrorCode };

/**
 * The supplier draft, asked for on the planner's click only (the call runs the email agent and
 * writes an audit row). The text can be edited here and never leaves the browser: copying it or
 * opening the mail app logs the kind and the language, nothing else. The tool sends nothing.
 */
function DraftBox({ detail, lang, asOf, mode, notify }: { detail: Detail } & Pick<PageProps, "lang" | "asOf" | "mode" | "notify">) {
  const t = ui[lang];
  const [box, setBox] = useState<DraftState>({ state: "idle" });
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  const show = () => {
    setBox({ state: "loading" });
    api.draft(asOf, detail.key, mode, lang).then(
      (draft) => {
        setText(draft.body);
        setBox({ state: "ok", draft });
      },
      (error: unknown) => setBox({ state: "error", code: error instanceof ApiError ? error.code : "agent_error" }),
    );
  };

  const use = async (kind: DraftUse, draft: SupplierDraft) => {
    setBusy(true);
    try {
      if (kind === "draft_copied") await session.copy(`${draft.subject}\n\n${text}`);
      else session.openMail(draft.subject, text);
      await api.draftUse(asOf, detail.key, mode, { kind, language: draft.language, event_key: detail.event_key });
      notify(kind === "draft_copied" ? t.copied : t.openedMail);
    } catch {
      notify(t.notLogged); // the clipboard or the audit call failed: say so, the draft stays on screen
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="detail-section suggested-section" aria-label={t.draft}>
      <div className="detail-section-title">
        <div>
          <span className="detail-label">{t.draft}</span>
        </div>
      </div>
      {box.state === "idle" && (
        <button className="state-action" onClick={show}>
          {t.showDraft}
        </button>
      )}
      {box.state === "loading" && <Loading lang={lang} />}
      {box.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(box.code, lang, asOf)}
        </p>
      )}
      {box.state === "ok" && !box.draft.drafted && (
        <p className="inline-alert" role="status">
          {t.draftRefused} {box.draft.refused_reason}
        </p>
      )}
      {box.state === "ok" && box.draft.drafted && (
        <div className="draft-card editing">
          <div className="draft-head">
            <div>
              <span>{t.subject}</span>
              <strong>{box.draft.subject}</strong>
            </div>
          </div>
          <textarea aria-label={t.draftText} value={text} onChange={(event) => setText(event.target.value)} />
          <div className="draft-actions">
            <button disabled={busy} onClick={() => use("draft_copied", box.draft)}>
              <Icon name="clipboard" size={15} />
              {t.copyDraft}
            </button>
            <button disabled={busy} onClick={() => use("draft_opened", box.draft)}>
              <Icon name="mail" size={15} />
              {t.openMail}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

const ACTIONS: readonly PlannerAction[] = ["accept", "edit", "reject"];

/** Accept, edit or reject the proposal: one audit row per click, so the buttons lock while it is saved. */
function DecisionBox({
  detail,
  lang,
  asOf,
  mode,
  notify,
  onSaved,
  onChanged,
}: { detail: Detail; onSaved: () => void; onChanged: () => void } & Pick<PageProps, "lang" | "asOf" | "mode" | "notify">) {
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
    api.decide(asOf, detail.key, mode, { planner_action: action, event_key: detail.event_key, reason: reason.trim() }).then(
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
            {pending ? t.saving : t[action]}
          </button>
        ))}
      </div>
      {error && (
        <p className="inline-alert" role="alert">
          {errorText(error, lang, asOf)}{" "}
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

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

export function EventDetail({ me, lang, asOf, mode, route, notify }: PageProps) {
  const t = ui[lang];
  const key = route.key ?? "";
  const detail = useLoad(`event|${key}|${asOf}|${mode}`, () => api.event(asOf, key, mode));
  const links = useLoad(`links|${key}|${asOf}|${mode}`, () => api.links(asOf, key, mode));
  const decisions = useLoad(`decisions|${key}|${asOf}`, () => api.decisions(asOf, key));
  const [linksShown, setLinksShown] = useState(LINKS_STEP);
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const canAct = me.capabilities.includes("act_on_events");
  const back = formatRoute({ page: "today", asOf: route.asOf, mode });

  const reloadAll = () => {
    detail.reload();
    links.reload();
    decisions.reload();
  };

  if (detail.state === "loading") return <Loading lang={lang} />;
  if (detail.state === "error") return <ErrorState code={detail.code} lang={lang} lastDay={lastDay} route={route} onRetry={reloadAll} />;

  const item = detail.data;
  const { event, arrival, proposal } = item;
  const summary = item.impact.summary;
  const stock = stockLine(item, lang);
  const split = arrival.arrivals.length > 1;
  const poLine = [event.po_line.a, event.po_line.s, event.po_line.n, event.po_line.r].join(" / ");

  return (
    <div className="case-detail">
      <a className="detail-close" href={back}>
        <Icon name="close" size={17} />
        {t.close}
      </a>
      <header className="detail-hero">
        <div className="detail-supplier">
          <span aria-hidden="true">
            <Icon name={item.source === "predicted" ? "spark" : "mail"} />
          </span>
          <div>
            <small>{t.event}</small>
            <h1>{event.po_supplier}</h1>
          </div>
        </div>
        <div className="detail-hero-status">
          <SourceBadge source={item.source} lang={lang} />
          {item.link_by_hand && <ByHandMark lang={lang} />}
          <UrgencyBadge urgency={proposal.urgency} lang={lang} />
        </div>
      </header>

      <div className="status-why-grid">
        <section>
          <span className="detail-label">01 · {t.status}</span>
          <div className="status-value">
            <UrgencyBadge urgency={proposal.urgency} lang={lang} />
            <strong>{t[proposal.action]}</strong>
          </div>
        </section>
        <section>
          <span className="detail-label">02 · {t.why}</span>
          <p>{item.text.reason[lang]}</p>
          {item.text.reason_line && <p>{item.text.reason_line[lang]}</p>}
        </section>
      </div>

      <section className="detail-section" aria-label={t.summary}>
        <div className="detail-section-title">
          <div>
            <span className="detail-label">03 · {t.summary}</span>
            <h2>{poLine}</h2>
          </div>
        </div>
        <dl className="email-meta event-facts">
          <Fact label={t.item}>
            {event.item ?? "—"}
            {describe(event.item, item.item_descriptions) && <small data-testid="item-description"> · {describe(event.item, item.item_descriptions)}</small>}
          </Fact>
          <Fact label={t.qty}>{fmtNum(event.qty_used, lang, 2)}</Fact>
          <Fact label={t.originalPromise}>{fmtDay(event.d_original, lang)}</Fact>
          <Fact label={t.newDate}>{fmtDay(event.new_date, lang)}</Fact>
          <Fact label={t.expectedArrival}>
            <span data-testid="arrivals" data-split={split}>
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
            {t[`conf_${item.link_confidence}`]} {item.link_by_hand && <ByHandMark lang={lang} />}
          </Fact>
          {item.supplier && (
            <Fact label={t.supplierHistory}>{fill(t.supplierHistoryLine, { n: item.supplier.n_lines, pct: fmtPct(item.supplier.late_share, lang) })}</Fact>
          )}
          {stock && (
            <Fact label={t.stock}>
              <span data-testid="stock-line">{stock}</span>
            </Fact>
          )}
        </dl>
      </section>

      {me.show_email_text && item.source === "announced" && <EmailBox detail={item} lang={lang} asOf={asOf} mode={mode} key={item.event_key} />}

      <section className="detail-section" aria-label={t.impact}>
        <div className="detail-section-title">
          <div>
            <span className="detail-label">04 · {t.impact}</span>
            <h2>{t.impactTitle}</h2>
          </div>
          <span className="message-count" data-testid="impact-counts">
            {fill(t.prodOrdersHit, { n: summary.prod_orders_hit })} · {fill(t.customerLinesLate, { n: summary.customer_lines_hit })}
            <Est lang={lang} />
          </span>
        </div>
        {links.state === "loading" && <Loading lang={lang} />}
        {links.state === "error" && <ErrorState code={links.code} lang={lang} lastDay={lastDay} route={route} onRetry={links.reload} />}
        {links.state === "ok" &&
          (() => {
            const all = links.data.items;
            const total = links.data.total || all.length;
            const lines = customerLines(all);
            // the server counts over every link of the event; a page's rows never set the numbers
            const linesTotal = links.data.customer_lines_total ?? lines.length;
            const linesLate = links.data.customer_lines_late ?? summary.customer_lines_hit;
            return (
              <>
                {all.length === 0 ? (
                  <div className="board-empty">
                    <Icon name="check" />
                    <span>{t.nothing}</span>
                  </div>
                ) : (
                  <ul className="impact-cascade" aria-label={t.impactTitle}>
                    {all.slice(0, linksShown).map((link, index) => (
                      <LinkPath link={link} lang={lang} descriptions={links.data.item_descriptions} key={index} />
                    ))}
                  </ul>
                )}
                <p className="links-count" data-testid="links-count">
                  {fill(t.linksShown, { n: Math.min(linksShown, all.length), total })}{" "}
                  {all.length > linksShown && (
                    <button className="state-action" onClick={() => setLinksShown(linksShown + LINKS_STEP)}>
                      {t.showMore}
                    </button>
                  )}
                </p>
                {lines.length > 0 && (
                  <table className="customer-lines">
                    <caption data-testid="customer-lines-caption">
                      {t.customerLines} · {fill(t.customerLinesCount, { late: linesLate, total: linesTotal })}
                      {lines.length < linesTotal && <> · {fill(t.customerLinesShown, { n: lines.length, total: linesTotal })}</>}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">{t.customer}</th>
                        <th scope="col">{t.due}</th>
                        <th scope="col">
                          {t.status} <Est lang={lang} />
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {lines.map((line) => (
                        <tr key={line.id} data-customer-line data-late={line.late}>
                          <th scope="row">
                            {line.customer ?? "—"} <small>{line.id}</small>
                          </th>
                          <td>{fmtDay(line.due, lang)}</td>
                          <td>
                            <span className={`outcome ${line.late ? "late" : "safe"}`}>{line.late ? t.late : t.safe}</span>{" "}
                            {line.slack !== null && fill(t.slack, { n: fmtNum(line.slack, lang) })}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </>
            );
          })()}
      </section>

      <MrpSection eventKey={key} lang={lang} asOf={asOf} mode={mode} descriptions={links.state === "ok" ? links.data.item_descriptions : undefined} />

      <section className="detail-section suggested-section" aria-label={t.proposal}>
        <div className="detail-section-title">
          <div>
            <span className="detail-label">05 · {t.proposal}</span>
            <h2>{t.proposalTitle}</h2>
          </div>
        </div>
        <div className="action-recommendation">
          <span className="recommendation-icon" aria-hidden="true">
            <Icon name="spark" />
          </span>
          <div>
            <strong>{t[proposal.action]}</strong>
            {proposal.partial_qty !== null && proposal.partial_by !== null && (
              <p>
                {fill(t.partial, { qty: fmtNum(proposal.partial_qty, lang, 2), date: fmtDay(proposal.partial_by, lang) })}
                <Est lang={lang} />
              </p>
            )}
            <p>{t.trace}:</p>
            <ul className="trace-list">
              {item.text.trace.map((line, index) => (
                <li key={index}>{line[lang]}</li>
              ))}
            </ul>
          </div>
        </div>
        <p className="nothing-sent" data-testid="nothing-sent">
          {t.nothingSent}
        </p>
        {canAct ? (
          <DecisionBox detail={item} lang={lang} asOf={asOf} mode={mode} notify={notify} onSaved={decisions.reload} onChanged={reloadAll} />
        ) : (
          <p className="inline-alert">{t.noRight}</p>
        )}
      </section>

      {item.link_by_hand ? (
        <section className="detail-section" aria-label={t.draft}>
          <p className="inline-alert" data-testid="no-draft">
            <ByHandMark lang={lang} /> {t.noDraftByHand}
          </p>
        </section>
      ) : (
        canAct && proposal.action !== "accept" && <DraftBox detail={item} lang={lang} asOf={asOf} mode={mode} notify={notify} key={item.event_key} />
      )}

      <section className="detail-section" aria-label={t.log}>
        <div className="detail-section-title">
          <div>
            <span className="detail-label">{t.log}</span>
          </div>
        </div>
        {decisions.state === "loading" && <Loading lang={lang} />}
        {decisions.state === "error" && <ErrorState code={decisions.code} lang={lang} lastDay={lastDay} route={route} onRetry={decisions.reload} />}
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

      <AssistantPanel eventKey={key} asOf={asOf} mode={mode} lang={lang} defaultDate={arrival.arrivals[arrival.arrivals.length - 1]?.on ?? event.new_date} key={`${key}|${lang}`} />
    </div>
  );
}
