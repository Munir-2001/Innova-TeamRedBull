// Supplier analysis: Iadi's podium and leaderboard on the engine's supplier numbers
// (`/api/ui/suppliers`): per supplier account, only what was known at the day (lines ordered by
// then, receipts by then, delay emails sent by then, the risk scores of the week). The score is
// the on-time share of received lines (within 7 days of the original promise); a supplier with too
// few received lines has no score and stays off the podium. Her confirmation accuracy, reply time
// and 12-month history have no data behind them yet and are not drawn.
import { useMemo, useState } from "react";

import * as api from "../api/client";
import type { SupplierScore } from "../api/types";
import { useLoad } from "../api/useLoad";
import { SupplierDrawer } from "../components/SupplierDrawer";
import { fill, fmtDay } from "../format";
import { ui } from "../i18n";
import { ui as labels } from "../labels";
import { formatRoute } from "../route";
import { Icon } from "../ui/Icon";
import { ErrorState, Loading } from "../ui/States";
import type { PageProps } from "./props";

type SortKey = "score" | "on_time_pct" | "avg_delay_days" | "open_po_lines" | "lines_at_risk" | "trend";

const MEDAL = ["gold", "silver", "bronze"];
/** Lower is better for these columns. */
const ASCENDING: readonly SortKey[] = ["avg_delay_days"];

/** null (no score, too few lines) always sorts last. */
function compare(a: number | null, b: number | null, ascending: boolean): number {
  if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1;
  return ascending ? a - b : b - a;
}

export function SuppliersPage({ me, lang, asOf, mode, route }: PageProps) {
  const en = lang === "en";
  const L = labels[lang];
  const day = useMemo(() => ({ asOf, mode }), [asOf, mode]);
  const suppliers = useLoad(`suppliers|${asOf}`, () => api.listSuppliers(day));
  const [sort, setSort] = useState<SortKey>("score");
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const list = useMemo(() => (suppliers.state === "ok" ? suppliers.data : []), [suppliers]);
  const selectedId = route.page === "suppliers" ? (route.key ?? null) : null;

  const byScore = useMemo(() => [...list].filter((s) => s.score !== null).sort((a, b) => compare(a.score, b.score, false)), [list]);
  const rows = useMemo(() => [...list].sort((a, b) => compare(a[sort], b[sort], ASCENDING.includes(sort))), [list, sort]);
  const selected = list.find((s) => s.id === selectedId) ?? null;
  const rank = (s: SupplierScore) => (s.score === null ? null : byScore.indexOf(s) + 1);
  const hrefOf = (id: string | null) => formatRoute({ page: "suppliers", key: id ?? undefined, asOf: route.asOf, mode });

  const col = (key: SortKey, enLabel: string, itLabel: string) => (
    <button className={sort === key ? "active" : ""} onClick={() => setSort(key)} aria-pressed={sort === key}>
      {en ? enLabel : itLabel}
      {sort === key && <Icon name="down" size={11} />}
    </button>
  );

  return (
    <div className="supplier-page">
      <section className="welcome">
        <div>
          <span className="page-kicker">{en ? "Performance intelligence" : "Intelligence prestazioni"}</span>
          <h1>{ui[lang].suppliers}</h1>
          <p>
            {en
              ? "Per supplier account: the share of received lines that arrived within 7 days of the original promise, open lines, lines the risk model flags, and delay emails. Only what was known on the day."
              : "Per conto fornitore: la quota di righe ricevute entro 7 giorni dalla promessa originale, righe aperte, righe segnalate dal modello di rischio ed email di ritardo. Solo ciò che era noto nel giorno."}
          </p>
        </div>
        {suppliers.state === "ok" && (
          <div className="sync-state">
            <i />
            <span>
              {fmtDay(asOf, lang)}
              <small>{en ? `${list.length} suppliers · ${byScore.length} scored` : `${list.length} fornitori · ${byScore.length} con punteggio`}</small>
            </span>
          </div>
        )}
      </section>

      {suppliers.state === "loading" && <Loading lang={lang} />}
      {suppliers.state === "error" && <ErrorState code={suppliers.code} lang={lang} lastDay={lastDay} route={route} onRetry={suppliers.reload} />}
      {suppliers.state === "ok" && list.length === 0 && (
        <div className="board-empty">
          <Icon name="check" />
          <span>{L.nothing}</span>
        </div>
      )}
      {suppliers.state === "ok" && list.length > 0 && (
        <>
          {byScore.length >= 3 && (
            <section className="sb-podium" aria-label={en ? "Best on-time share" : "Migliore puntualità"}>
              {[byScore[1], byScore[0], byScore[2]].map((s) => {
                const r = rank(s) ?? 0;
                return (
                  <a key={s.id} className={`sb-podium-card place-${r} ${selected?.id === s.id ? "active" : ""}`} href={hrefOf(s.id)}>
                    <span className={`sb-medal ${MEDAL[r - 1]}`}>
                      <Icon name="trophy" size={16} />
                      {r}
                    </span>
                    <span className="score-ring" style={{ "--score": `${(s.score ?? 0) * 3.6}deg` } as React.CSSProperties}>
                      <b>{s.score}</b>
                    </span>
                    <strong>{s.name}</strong>
                    <em>
                      {s.on_time_pct}% {en ? "on time" : "puntuali"}
                    </em>
                    <i className="sb-step" />
                  </a>
                );
              })}
            </section>
          )}

          <section className="table-card sb-board">
            <div className="table-title">
              <div>
                <h2>
                  <Icon name="trophy" size={15} /> {en ? "Supplier leaderboard" : "Classifica fornitori"}
                </h2>
                <p>{en ? "Click a column to re-rank. Click a supplier for its numbers and the day's delays." : "Clicca una colonna per riordinare, un fornitore per i suoi numeri e i ritardi del giorno."}</p>
              </div>
            </div>
            <div className="risk-table">
              <div className="sb-row sb-head">
                <span>#</span>
                <span>{en ? "SUPPLIER" : "FORNITORE"}</span>
                {col("score", "SCORE", "PUNTEGGIO")}
                {col("trend", "90 DAYS", "90 GIORNI")}
                {col("on_time_pct", "ON TIME", "PUNTUALITÀ")}
                {col("avg_delay_days", "AVG DELAY", "RITARDO MEDIO")}
                {col("open_po_lines", "OPEN LINES", "RIGHE APERTE")}
                {col("lines_at_risk", "AT RISK", "A RISCHIO")}
                <span>{en ? "DELAY EMAILS 90 D" : "EMAIL RITARDO 90 GG"}</span>
              </div>
              {rows.map((s, i) => {
                const r = rank(s);
                return (
                  <a key={s.id} className={`sb-row ${selected?.id === s.id ? "active" : ""}`} href={hrefOf(s.id)} data-supplier={s.id}>
                    <span className={`sb-rank ${r !== null && r <= 3 ? MEDAL[r - 1] : ""}`}>{sort === "score" ? (r ?? "—") : i + 1}</span>
                    <span className="sb-name">
                      <i aria-hidden="true">{s.initials}</i>
                      <span>
                        <strong>{s.name}</strong>
                        <small>{fill(en ? "{n} PO lines · {r} received" : "{n} righe PO · {r} ricevute", { n: s.lines ?? 0, r: s.orders_analysed })}</small>
                      </span>
                    </span>
                    <span>{s.score === null ? <small>{en ? "too few" : "poche"}</small> : <b className="sb-score">{s.score}</b>}</span>
                    <span className="sb-trend">
                      {s.trend === null ? (
                        <small>—</small>
                      ) : (
                        <em className={s.trend > 0 ? "up" : s.trend < 0 ? "down" : ""}>
                          {s.trend > 0 ? "+" : ""}
                          {s.trend}
                        </em>
                      )}
                    </span>
                    <span>
                      {s.on_time_pct === null ? (
                        <small>—</small>
                      ) : (
                        <>
                          <strong>{s.on_time_pct}%</strong>
                          <i className="sb-bar">
                            <b style={{ width: `${s.on_time_pct}%` }} />
                          </i>
                        </>
                      )}
                    </span>
                    <span>
                      <strong>{s.avg_delay_days === null ? "—" : `${s.avg_delay_days} ${en ? "d" : "gg"}`}</strong>
                    </span>
                    <span>
                      <strong>{s.open_po_lines}</strong>
                    </span>
                    <span>{s.lines_at_risk ? <b className="sb-risk">{s.lines_at_risk}</b> : <small>—</small>}</span>
                    <span>
                      <strong>{s.delay_emails_90d ?? 0}</strong>
                    </span>
                  </a>
                );
              })}
            </div>
          </section>

          {selected && (
            <SupplierDrawer
              lang={lang}
              day={day}
              summary={selected}
              rank={rank(selected)}
              total={byScore.length}
              closeHref={hrefOf(null)}
              stepHref={(dir) => {
                const i = rows.indexOf(selected);
                return hrefOf(rows[(i + dir + rows.length) % rows.length].id);
              }}
              caseHref={(key) => formatRoute({ page: "event", key, asOf: route.asOf, mode })}
            />
          )}
        </>
      )}
    </div>
  );
}
