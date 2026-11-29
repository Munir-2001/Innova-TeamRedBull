// Supplier profile: Iadi's drawer, kept to what the engine knows about the account on the day:
// why the score, its numbers, the items supplied most, and the day's delay items of this supplier
// (each opens its case). Her company and contact tabs, spend, lead time and history have no data
// behind them in the live app and are not drawn.
import { useEffect } from "react";

import * as api from "../api/client";
import { actionKey, flagsOf } from "../api/uncertainty";
import type { Lang, SupplierScore } from "../api/types";
import { useLoad } from "../api/useLoad";
import { fill } from "../format";
import { ui as labels } from "../labels";
import { tx } from "../lib/text";
import { Icon } from "../ui/Icon";
import { Loading } from "../ui/States";
import { UrgencyBadge } from "./Urgency";
import { priorityOf } from "../api/adapt";

export function SupplierDrawer({
  lang,
  day,
  summary: s,
  rank,
  total,
  closeHref,
  stepHref,
  caseHref,
}: {
  lang: Lang;
  day: api.Day;
  summary: SupplierScore;
  rank: number | null;
  total: number;
  closeHref: string;
  stepHref: (dir: -1 | 1) => string;
  caseHref: (key: string) => string;
}) {
  const en = lang === "en";
  const L = labels[lang];
  const events = useLoad(`events|${day.asOf}|${day.mode}`, () => api.api.events(day.asOf, day.mode));
  const delays = events.state === "ok" ? events.data.items.filter((card) => card.supplier === s.id) : [];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") window.location.hash = closeHref;
      if (e.key === "ArrowDown" || e.key === "ArrowRight") window.location.hash = stepHref(1);
      if (e.key === "ArrowUp" || e.key === "ArrowLeft") window.location.hash = stepHref(-1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [closeHref, stepHref]);

  return (
    <>
      <a className="sd-scrim" href={closeHref} aria-label={en ? "Close" : "Chiudi"} tabIndex={-1} />
      <aside className="sd-drawer" role="dialog" aria-label={s.name}>
        <header className="sd-head">
          <div className="sd-head-top">
            <span className="sd-rank">
              <Icon name="trophy" size={14} />
              {rank === null ? (en ? "Not ranked" : "Non in classifica") : `#${rank} ${en ? "of" : "su"} ${total}`}
            </span>
            <div className="sd-head-actions">
              <a href={stepHref(-1)} aria-label={en ? "Previous supplier" : "Fornitore precedente"}>
                <Icon name="up" size={16} />
              </a>
              <a href={stepHref(1)} aria-label={en ? "Next supplier" : "Fornitore successivo"}>
                <Icon name="down" size={16} />
              </a>
              <a href={closeHref} aria-label={en ? "Close" : "Chiudi"}>
                <Icon name="x" size={16} />
              </a>
            </div>
          </div>
          <div className="sd-id">
            <span className="sd-initials" aria-hidden="true">
              {s.initials}
            </span>
            <div>
              <h2>{s.name}</h2>
              <p>{fill(en ? "{n} PO lines ordered · {r} received" : "{n} righe PO ordinate · {r} ricevute", { n: s.lines ?? 0, r: s.orders_analysed })}</p>
            </div>
            {s.score !== null && (
              <span className="score-ring sd-ring" style={{ "--score": `${s.score * 3.6}deg` } as React.CSSProperties}>
                <b>{s.score}</b>
              </span>
            )}
          </div>
          <div className="sd-facts">
            <div>
              <small>{en ? "Open lines" : "Righe aperte"}</small>
              <b>{s.open_po_lines}</b>
            </div>
            <div>
              <small>{en ? "Lines at risk" : "Righe a rischio"}</small>
              <b className={s.lines_at_risk ? "bad" : ""}>{s.lines_at_risk}</b>
            </div>
            <div>
              <small>{en ? "Delay emails, 90 days" : "Email di ritardo, 90 giorni"}</small>
              <b>{s.delay_emails_90d ?? 0}</b>
            </div>
            <div>
              <small>{en ? "Delays on this day" : "Ritardi in questo giorno"}</small>
              <b className={delays.length ? "bad" : ""}>{events.state === "ok" ? delays.length : "…"}</b>
            </div>
          </div>
        </header>

        <div className="sd-body">
          <div className="score-explanation">
            <Icon name="spark" />
            <div>
              <span>{en ? "Why this score" : "Perché questo punteggio"}</span>
              <p>{tx(s.reason, lang)}</p>
            </div>
          </div>
          <div className="sd-kpis">
            <div>
              <small>{en ? "On time (≤ 7 days late)" : "Puntuali (≤ 7 giorni)"}</small>
              <b>{s.on_time_pct === null ? "—" : `${s.on_time_pct}%`}</b>
            </div>
            <div>
              <small>{en ? "Mean days late" : "Giorni di ritardo medi"}</small>
              <b>{s.avg_delay_days === null ? "—" : s.avg_delay_days}</b>
            </div>
            <div>
              <small>{en ? "Trend, 90 days" : "Tendenza, 90 giorni"}</small>
              <b>{s.trend === null ? "—" : `${s.trend > 0 ? "+" : ""}${s.trend}`}</b>
            </div>
            <div>
              <small>{en ? "Received lines" : "Righe ricevute"}</small>
              <b>{s.orders_analysed}</b>
            </div>
          </div>

          <section className="sd-card" aria-label={en ? "Delays on this day" : "Ritardi in questo giorno"}>
            <h3>
              {en ? "Delays on this day" : "Ritardi in questo giorno"} <em>{events.state === "ok" ? delays.length : ""}</em>
            </h3>
            {events.state === "loading" && <Loading lang={lang} />}
            {events.state === "ok" && delays.length === 0 && <p className="sd-muted">{en ? "No delay item of this supplier on this day." : "Nessun ritardo di questo fornitore in questo giorno."}</p>}
            {delays.map((card) => (
              <a className="sd-product" key={card.key} href={caseHref(card.key)}>
                <span>
                  <Icon name={card.source === "predicted" ? "spark" : "mail"} size={16} />
                </span>
                <div>
                  <strong>
                    {card.order_code} · {card.item ?? "—"}
                  </strong>
                  <small>
                    {L[actionKey(card.action, flagsOf(card.uncertainty))]} · {fill(L.customerLinesLate, { n: card.customer_lines_hit })}
                  </small>
                </div>
                <UrgencyBadge level={priorityOf(card.urgency)} lang={lang} priority />
              </a>
            ))}
          </section>

          <section className="sd-card">
            <h3>
              {en ? "Items supplied most" : "Articoli più forniti"} <em>{s.products.length}</em>
            </h3>
            {s.products.map((p) => (
              <div className="sd-product" key={p.code}>
                <span>
                  <Icon name="heatpump" size={16} />
                </span>
                <div>
                  <strong>
                    {p.code}
                    {p.name ? ` · ${p.name}` : ""}
                  </strong>
                  <small>
                    {p.deliveries} {en ? "received · on time" : "ricevute · puntuali"}
                  </small>
                </div>
                <i className="sb-bar">
                  <b style={{ width: `${p.otd_pct ?? 0}%` }} />
                </i>
                <b>{p.otd_pct === null ? "—" : `${p.otd_pct}%`}</b>
              </div>
            ))}
          </section>
        </div>
      </aside>
    </>
  );
}
