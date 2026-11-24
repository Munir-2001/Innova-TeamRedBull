import { api } from "../api/client";
import type { CustomerLine } from "../api/engine";
import { useLoad } from "../api/useLoad";
import { fill, fmtDay, fmtNum } from "../format";
import { ui } from "../labels";
import { formatRoute } from "../route";
import { ByHandMark, SourceBadge, UrgencyBadge } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { ErrorState, Est, Loading } from "../ui/States";
import type { PageProps } from "./props";

/** The customer line's display key: the three parts the engine joins on (a / n / r). */
export function lineCode(line: Pick<CustomerLine, "ca" | "cn" | "cr">): string {
  return [line.ca ?? "—", line.cn, line.cr ?? "—"].join(" / ");
}

/**
 * Customer deliveries at risk (screen 4): the day's engine impact links grouped by customer line
 * (`/api/ui/customers`), never the v1 delivery list, which reads final-value dates. Read-only for
 * every role; a planner can open the delay behind a line, sales sees which delay it is.
 */
export function Customers({ me, lang, asOf, mode, route }: PageProps) {
  const t = ui[lang];
  const lines = useLoad(`customers|${asOf}|${mode}`, () => api.customers(asOf, mode));
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const canOpenEvents = me.screens.includes("event");

  return (
    <div className="risk-page customers-page">
      <section className="welcome">
        <div>
          <span className="page-kicker">{t.customersKicker}</span>
          <h1>{t.customers}</h1>
          <p>{t.customersDescription}</p>
          <p className="read-only-note" data-testid="read-only">
            <Icon name="file" size={14} />
            {t.readOnly}
          </p>
        </div>
      </section>
      {lines.state === "loading" && <Loading lang={lang} />}
      {lines.state === "error" && <ErrorState code={lines.code} lang={lang} lastDay={lastDay} route={route} onRetry={lines.reload} />}
      {lines.state === "ok" &&
        (() => {
          const { items, total, late } = lines.data;
          const byHand = items.filter((line) => line.link_by_hand).length;
          const tiles = [
            { id: "total", tone: "blue", icon: "user", value: total, label: t.customerLinesReached },
            { id: "late", tone: "red", icon: "clock", value: late, label: t.customerLinesLateTile },
            { id: "by-hand", tone: "amber", icon: "search", value: byHand, label: t.customersByHand },
          ];
          return (
            <>
              <section className="metric-row" aria-label={t.customersKicker}>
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
                    <h2>{t.customersTable}</h2>
                    <p data-testid="shown-count">
                      {total > items.length ? fill(t.nOfTotal, { n: items.length, total }) : fill(t.items, { n: items.length })} ·{" "}
                      {fill(t.customerLinesCount, { late, total })}
                    </p>
                  </div>
                </div>
                {items.length === 0 ? (
                  <div className="board-empty" data-testid="empty-day">
                    <Icon name="check" />
                    <span>{fill(t.emptyCustomers, { date: fmtDay(asOf, lang) })}</span>
                    {lastDay !== asOf && (
                      <a className="state-action" href={formatRoute({ ...route, asOf: lastDay })}>
                        {fill(t.goToDay, { date: fmtDay(lastDay, lang) })}
                      </a>
                    )}
                  </div>
                ) : (
                  <div className="risk-table">
                    <table className="risk-grid customer-grid">
                      <thead>
                        <tr>
                          <th scope="col">{t.colCustomerLine}</th>
                          <th scope="col">{t.colDue}</th>
                          <th scope="col">
                            {t.colCompletion} <Est lang={lang} />
                          </th>
                          <th scope="col">
                            {t.colMargin} <Est lang={lang} />
                          </th>
                          <th scope="col">{t.colDelays}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {items.map((line) => (
                          <tr key={lineCode(line)} data-row={lineCode(line)} data-late={line.late}>
                            <th scope="row">
                              <strong>{lineCode(line)}</strong>
                              <small>
                                {t.colCustomer} {line.customer ?? "—"}
                              </small>
                              {line.confidence && <small>{t[`conf_${line.confidence}`]}</small>}
                              {line.link_by_hand && <ByHandMark lang={lang} />}
                            </th>
                            <td>{fmtDay(line.customer_due, lang)}</td>
                            <td>{fmtDay(line.new_completion, lang)}</td>
                            <td>
                              <span className={`outcome ${line.late ? "late" : "safe"}`}>
                                <Icon name={line.late ? "clock" : "check"} size={13} />
                                {line.late ? t.late : t.safe}
                              </span>
                              {line.worst_slack !== null && <small>{fill(t.slack, { n: fmtNum(line.worst_slack, lang) })}</small>}
                            </td>
                            <td>
                              <ul className="line-delays">
                                {line.items.map((item) => (
                                  <li key={item.key} data-late={item.late}>
                                    <UrgencyBadge urgency={item.urgency} lang={lang} />{" "}
                                    {canOpenEvents ? (
                                      <a href={formatRoute({ page: "event", key: item.key, asOf, mode })}>{item.order_code}</a>
                                    ) : (
                                      <span>{item.order_code}</span>
                                    )}{" "}
                                    <small>
                                      {t.colSupplier} {item.supplier}
                                    </small>{" "}
                                    <SourceBadge source={item.source} lang={lang} />
                                    {item.estimated && <Est lang={lang} />}
                                  </li>
                                ))}
                              </ul>
                              <small>{fill(t.linksCount, { n: line.links })}</small>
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
