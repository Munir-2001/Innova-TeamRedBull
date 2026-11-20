import { api } from "../api/client";
import { useLoad } from "../api/useLoad";
import { describe, fill, fmtDay, fmtNum, fmtPct } from "../format";
import { ui } from "../i18n";
import { formatRoute } from "../route";
import { ByHandMark, SourceBadge, UrgencyBadge } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { ErrorState, Est, Loading } from "../ui/States";
import type { PageProps } from "./props";

/**
 * Every item of the day as a table, highest engine priority first. It reads the same engine run
 * as Today (`/api/ui/events`), never the v1 line list: that one uses final-value dates.
 */
export function OrdersAtRisk({ me, lang, asOf, mode, route }: PageProps) {
  const t = ui[lang];
  const events = useLoad(`events|${asOf}|${mode}`, () => api.events(asOf, mode));
  const lastDay = me.last_complete_day ?? me.max_as_of;

  return (
    <div className="risk-page">
      <section className="welcome">
        <div>
          <span className="page-kicker">{t.riskKicker}</span>
          <h1>{t.risk}</h1>
          <p>{t.riskDescription}</p>
        </div>
      </section>
      {events.state === "loading" && <Loading lang={lang} />}
      {events.state === "error" && <ErrorState code={events.code} lang={lang} lastDay={lastDay} route={route} onRetry={events.reload} />}
      {events.state === "ok" &&
        (() => {
          const { summary } = events.data;
          const total = summary.announced + summary.predicted;
          // the engine's number decides the order; equal priorities keep the engine's order
          const items = [...events.data.items].sort((a, b) => b.priority - a.priority);
          const descriptions = events.data.item_descriptions;
          const tiles = [
            { id: "total", tone: "red", icon: "package", value: total, label: t.openRisks },
            { id: "announced", tone: "amber", icon: "mail", value: summary.announced, label: t.announcedByEmail },
            { id: "predicted", tone: "blue", icon: "spark", value: summary.predicted, label: t.predictedByModel },
            { id: "by-hand", tone: "green", icon: "search", value: summary.link_by_hand, label: t.linksByHand },
          ];
          return (
            <>
              <section className="metric-row" aria-label={t.riskKicker}>
                {tiles.map((tile) => (
                  <div key={tile.id} data-tile={tile.id}>
                    <span className={`metric-icon ${tile.tone}`} aria-hidden="true">
                      <Icon name={tile.icon} />
                    </span>
                    <p>
                      <b>{fmtNum(tile.value, lang)}</b>
                      <small>{tile.label}</small>
                    </p>
                  </div>
                ))}
              </section>
              <section className="table-card">
                <div className="table-title">
                  <div>
                    <h2>{t.riskTable}</h2>
                    <p data-testid="shown-count">
                      {total > items.length ? fill(t.nOfTotal, { n: items.length, total }) : fill(t.items, { n: items.length })} · {t.priorityOrder}
                    </p>
                  </div>
                </div>
                {items.length === 0 ? (
                  <div className="board-empty" data-testid="empty-day">
                    <Icon name="check" />
                    <span>{fill(t.emptyDay, { date: fmtDay(asOf, lang) })}</span>
                    {lastDay !== asOf && (
                      <a className="state-action" href={formatRoute({ ...route, asOf: lastDay })}>
                        {fill(t.goToDay, { date: fmtDay(lastDay, lang) })}
                      </a>
                    )}
                  </div>
                ) : (
                  <div className="risk-table">
                    <table className="risk-grid">
                      <thead>
                        <tr>
                          <th scope="col">{t.colPriority}</th>
                          <th scope="col">{t.colPoLine}</th>
                          <th scope="col">{t.colSupplier}</th>
                          <th scope="col">{t.colItem}</th>
                          <th scope="col">{t.colRequired}</th>
                          <th scope="col">
                            {t.colExpected} <Est lang={lang} />
                          </th>
                          <th scope="col">{t.colSource}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {items.map((card) => (
                          <tr key={card.key} data-row={card.key} data-source={card.source}>
                            <td>
                              <UrgencyBadge urgency={card.urgency} lang={lang} />
                              <small>{fmtNum(card.priority, lang, 2)}</small>
                            </td>
                            <th scope="row">
                              <a href={formatRoute({ page: "event", key: card.key, asOf, mode })}>{card.order_code}</a>
                              {card.link_by_hand && <ByHandMark lang={lang} />}
                            </th>
                            <td>{card.supplier}</td>
                            <td>
                              <strong>{card.item ?? "—"}</strong>
                              {describe(card.item, descriptions) && <small data-testid="item-description">{describe(card.item, descriptions)}</small>}
                              <small>{t[card.action]}</small>
                            </td>
                            <td>{fmtDay(card.d_original, lang)}</td>
                            <td>
                              {fmtDay(card.new_arrival, lang)}
                              {card.delay_days !== null && <small>+{fill(t.days, { n: card.delay_days })}</small>}
                            </td>
                            <td>
                              <SourceBadge source={card.source} lang={lang} />
                              {card.p_late !== null && <small>{fill(t.pLate, { pct: fmtPct(card.p_late, lang) })}</small>}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          );
        })()}
    </div>
  );
}
