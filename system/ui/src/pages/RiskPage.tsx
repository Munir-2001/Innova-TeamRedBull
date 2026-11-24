// Orders at risk: Iadi's page on the engine's day. Every item of the day (announced by a supplier
// email, or predicted by the risk model as of the day) as an at-risk PO line, highest engine
// priority first. It reads the same engine run as Supplier follow-up (`/api/ui/events`), never
// the v1 line list (that one uses final-value dates). The engine gives no money value, so the
// "at stake" column is the customer lines it computes late.
import { useEffect, useMemo, useState } from "react";

import * as api from "../api/client";
import type { RiskOrder, RiskSource } from "../api/types";
import { useLoad } from "../api/useLoad";
import { UrgencyBadge, UrgencyLegend } from "../components/Urgency";
import { fill, fmtDay, fmtNum, fmtPct } from "../format";
import { ui } from "../i18n";
import { ui as labels } from "../labels";
import { dm, tx } from "../lib/text";
import { formatRoute } from "../route";
import { ByHandMark } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { ErrorState, Est, Loading } from "../ui/States";
import type { PageProps } from "./props";

type Filter = "all" | RiskSource;
type Sort = "priority" | "customers" | "date";

const SOURCE: Partial<Record<RiskSource, { en: string; it: string; icon: string }>> = {
  email: { en: "Supplier email", it: "Email fornitore", icon: "mail" },
  model: { en: "Risk model", it: "Modello di rischio", icon: "spark" },
};
const FILTERS: Filter[] = ["all", "email", "model"];

export function RiskPage({ me, lang, asOf, mode, route, onCountChange }: PageProps & { onCountChange: (n: number) => void }) {
  const en = lang === "en";
  const L = labels[lang];
  const day = useMemo(() => ({ asOf, mode }), [asOf, mode]);
  const risk = useLoad(`risk|${asOf}|${mode}`, () => api.getRisk(day));
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("priority");
  const [open, setOpen] = useState<string | null>(null);
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const orders = useMemo(() => (risk.state === "ok" ? risk.data.orders : []), [risk]);

  useEffect(() => {
    if (risk.state === "ok") onCountChange(risk.data.orders.length);
  }, [risk, onCountChange]);

  const rows = useMemo(() => {
    const list = orders.filter((o) => filter === "all" || o.source === filter);
    // the engine's number decides the default order; equal values keep the engine's order
    const key: Record<Sort, (o: RiskOrder) => number> = {
      priority: (o) => -(o.live?.priority ?? 0),
      customers: (o) => -(o.live?.customer_lines_hit ?? 0),
      date: (o) => (o.required ? new Date(o.required).getTime() : Number.MAX_SAFE_INTEGER),
    };
    return [...list].sort((a, b) => key[sort](a) - key[sort](b));
  }, [orders, filter, sort]);

  const caseHref = (o: RiskOrder) => formatRoute({ page: "event", key: o.id, asOf: route.asOf, mode });

  return (
    <div className="risk-page">
      <section className="welcome">
        <div>
          <span className="page-kicker">{L.riskKicker}</span>
          <h1>{ui[lang].risk}</h1>
          <p>{L.riskDescription}</p>
        </div>
        <div className="sync-state">
          <i />
          <span>
            {en ? "Engine run of the day" : "Calcolo del motore del giorno"}
            <small>{fmtDay(asOf, lang)}</small>
          </span>
        </div>
      </section>

      {risk.state === "loading" && <Loading lang={lang} />}
      {risk.state === "error" && <ErrorState code={risk.code} lang={lang} lastDay={lastDay} route={route} onRetry={risk.reload} />}
      {risk.state === "ok" && (
        <>
          <section className="metric-row" aria-label={L.riskKicker}>
            <div data-tile="total">
              <span className="metric-icon red">
                <Icon name="package" />
              </span>
              <p>
                <b>{fmtNum(orders.length, lang)}</b>
                <small>{L.openRisks}</small>
              </p>
            </div>
            <div data-tile="high">
              <span className="metric-icon amber">
                <Icon name="alert" />
              </span>
              <p>
                <b>{fmtNum(orders.filter((o) => o.urgency === "high").length, lang)}</b>
                <small>{en ? "High urgency" : "Urgenza alta"}</small>
              </p>
            </div>
            <div data-tile="sources">
              <span className="metric-icon blue">
                <Icon name="mail" />
              </span>
              <p>
                <b>
                  {orders.filter((o) => o.source === "email").length} / {orders.filter((o) => o.source === "model").length}
                </b>
                <small>{en ? "From emails / from the risk model" : "Da email / dal modello di rischio"}</small>
              </p>
            </div>
            <div data-tile="by-hand">
              <span className="metric-icon green">
                <Icon name="search" />
              </span>
              <p>
                <b>{fmtNum(orders.filter((o) => o.live?.link_by_hand).length, lang)}</b>
                <small>{L.linksByHand}</small>
              </p>
            </div>
          </section>

          <UrgencyLegend lang={lang} priority />

          <section className="table-card">
            <div className="table-title">
              <div>
                <h2>{L.riskTable}</h2>
                <p data-testid="shown-count">
                  {fill(L.items, { n: rows.length })} · {en ? "click a line to see why it is at risk and what it affects" : "clicca una riga per vedere perché è a rischio e cosa coinvolge"}
                </p>
              </div>
              <div className="rk-controls">
                <div className="email-toggle" role="group" aria-label={L.colSource}>
                  {FILTERS.map((f) => (
                    <button key={f} className={filter === f ? "active" : ""} aria-pressed={filter === f} onClick={() => setFilter(f)}>
                      {f === "all" ? (en ? "All" : "Tutti") : SOURCE[f]?.[lang]}
                    </button>
                  ))}
                </div>
                <label className="rk-sort">
                  <Icon name="filter" size={13} />
                  <span className="sr-only">{en ? "Sort" : "Ordina"}</span>
                  <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
                    <option value="priority">{en ? "Engine priority" : "Priorità del motore"}</option>
                    <option value="customers">{en ? "Most customer lines late" : "Più righe cliente in ritardo"}</option>
                    <option value="date">{en ? "Needed soonest" : "Necessari prima"}</option>
                  </select>
                </label>
              </div>
            </div>
            <div className="risk-table">
              <div className="rk-row risk-head" aria-hidden="true">
                <span>{en ? "URGENCY" : "URGENZA"}</span>
                <span>{en ? "PO LINE" : "RIGA PO"}</span>
                <span>{en ? "SUPPLIER" : "FORNITORE"}</span>
                <span>{en ? "ITEM" : "ARTICOLO"}</span>
                <span>{en ? "AGREED" : "CONCORDATA"}</span>
                <span>{en ? "EXPECTED" : "PREVISTA"}</span>
                <span>{en ? "CUSTOMERS" : "CLIENTI"}</span>
                <span>{en ? "SOURCE" : "FONTE"}</span>
                <span />
              </div>
              {rows.map((o) => {
                const isOpen = open === o.id;
                const live = o.live;
                const lateCust = live?.customer_lines_hit ?? 0;
                return (
                  <div className={`rk-item ${isOpen ? "open" : ""}`} key={o.id} id={`risk-${o.id}`} data-row={o.id} data-source={o.source === "model" ? "predicted" : "announced"}>
                    <button className="rk-row" onClick={() => setOpen(isOpen ? null : o.id)} aria-expanded={isOpen}>
                      <span>
                        <UrgencyBadge level={o.urgency} lang={lang} />
                      </span>
                      <span>
                        <strong>{o.po_line}</strong>
                        {live?.link_by_hand && <ByHandMark lang={lang} />}
                      </span>
                      <span>{o.supplier}</span>
                      <span>
                        <strong>{o.item}</strong>
                        {o.description && <small data-testid="item-description">{o.description}</small>}
                      </span>
                      <span>{o.required ? dm(o.required) : "—"}</span>
                      <span className={o.slip_days && o.slip_days > 0 ? "expected" : ""}>
                        {o.expected ? dm(o.expected) : "—"}
                        {o.slip_days !== null && (
                          <small>
                            {o.slip_days > 0 ? "+" : ""}
                            {fill(L.days, { n: o.slip_days })}
                          </small>
                        )}
                        <Est lang={lang} />
                      </span>
                      <span>
                        <strong>{lateCust}</strong>
                        <small>{lateCust ? (en ? "customer lines late" : "righe cliente in ritardo") : en ? "customers on time" : "clienti in tempo"}</small>
                      </span>
                      <span>
                        <b className={`source-badge ${o.source === "model" ? "model" : "email"}`}>
                          <Icon name={SOURCE[o.source]?.icon ?? "mail"} size={13} />
                          {SOURCE[o.source]?.[lang]}
                        </b>
                        {live?.p_late != null && <small>{fill(L.pLate, { pct: fmtPct(live.p_late, lang) })}</small>}
                      </span>
                      <span className="rk-chev">
                        <Icon name={isOpen ? "up" : "down"} size={14} />
                      </span>
                    </button>
                    {isOpen && (
                      <div className="rk-detail">
                        <div>
                          <h4>{en ? "Why it is at risk" : "Perché è a rischio"}</h4>
                          <p className="rk-why">{tx(o.why, lang)}</p>
                          <p className="rk-buffer">
                            <Icon name="clock" size={13} />
                            {en ? "Promised" : "Promessa"} {fmtDay(o.required, lang)} → {en ? "expected" : "prevista"} {fmtDay(o.expected, lang)}
                            <Est lang={lang} />
                          </p>
                        </div>
                        <div>
                          <h4>{en ? "What it affects" : "Cosa coinvolge"}</h4>
                          <div className="rk-chain">
                            <span>
                              <Icon name="truck" size={14} /> {o.item}
                            </span>
                            <Icon name="arrow" size={12} />
                            <span>
                              <Icon name="factory" size={14} /> {fill(L.prodOrdersHit, { n: live?.prod_orders_hit ?? 0 })}
                            </span>
                            <Icon name="arrow" size={12} />
                            <span>
                              <Icon name="user" size={14} /> {fill(L.customerLinesLate, { n: lateCust })}
                            </span>
                            <Est lang={lang} />
                          </div>
                          <div className="rk-next">
                            <Icon name="spark" size={14} />
                            <p>{tx(o.next_step, lang)}</p>
                          </div>
                          <div className="rk-actions">
                            <a className="rk-primary" href={caseHref(o)}>
                              <Icon name="arrow" size={13} /> {en ? "Open the case" : "Apri il caso"}
                            </a>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
              {!rows.length && (
                <div className="board-empty" data-testid="empty-day">
                  <Icon name="check" />
                  <span>{fill(L.emptyDay, { date: fmtDay(asOf, lang) })}</span>
                  {lastDay !== asOf && (
                    <a className="state-action" href={formatRoute({ ...route, asOf: lastDay })}>
                      {fill(L.goToDay, { date: fmtDay(lastDay, lang) })}
                    </a>
                  )}
                </div>
              )}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
