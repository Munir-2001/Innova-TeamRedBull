import { useState } from "react";

import { api } from "../api/client";
import type { EventCard, PlannerGroup } from "../api/types";
import { useLoad } from "../api/useLoad";
import { describe, fill, fmtDay, fmtPct } from "../format";
import { ui } from "../i18n";
import { formatRoute } from "../route";
import { ByHandMark, SourceBadge, UrgencyBadge } from "../ui/Badges";
import { Icon } from "../ui/Icon";
import { ErrorState, Est, Loading } from "../ui/States";
import type { PageProps } from "./props";

/** The engine's planner groups (never recomputed here), in tab order. */
const GROUPS: readonly PlannerGroup[] = ["late", "confirmed", "open_question"];
const URGENCIES = ["High", "Medium", "Low"] as const;

// an item of an older agent has no group: it stays visible under the first tab
const groupOf = (card: EventCard): PlannerGroup => card.group ?? "late";

export function Today({ me, lang, asOf, mode, route }: PageProps) {
  const t = ui[lang];
  const events = useLoad(`events|${asOf}|${mode}`, () => api.events(asOf, mode));
  const [chosen, setChosen] = useState<PlannerGroup | null>(null);
  const lastDay = me.last_complete_day ?? me.max_as_of;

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
          <p>{t.description}</p>
        </div>
      </section>
      {events.state === "loading" && <Loading lang={lang} />}
      {events.state === "error" && <ErrorState code={events.code} lang={lang} lastDay={lastDay} route={route} onRetry={events.reload} />}
      {events.state === "ok" &&
        (() => {
          const { items, summary, scope } = events.data;
          const descriptions = events.data.item_descriptions;
          const total = summary.announced + summary.predicted;
          if (items.length === 0) {
            return (
              <div className="board-empty" data-testid="empty-day">
                <Icon name="check" />
                <span>{fill(t.emptyDay, { date: fmtDay(asOf, lang) })}</span>
                {lastDay !== asOf && (
                  <a className="state-action" href={formatRoute({ ...route, asOf: lastDay })}>
                    {fill(t.goToDay, { date: fmtDay(lastDay, lang) })}
                  </a>
                )}
              </div>
            );
          }
          const group = chosen ?? GROUPS.find((g) => items.some((c) => groupOf(c) === g)) ?? "late";
          const shown = items.filter((c) => groupOf(c) === group);
          return (
            <div className="followup-layout">
              <section className="inbox-workspace">
                <ul className="urgency-counts" aria-label={t.countsByUrgency}>
                  {URGENCIES.map((urgency) => (
                    <li key={urgency} data-urgency={urgency}>
                      <UrgencyBadge urgency={urgency} lang={lang} /> <b>{summary.by_urgency[urgency] ?? 0}</b>
                    </li>
                  ))}
                </ul>
                {scope && <p className="scope-note">{t.scope}</p>}
                <div className="inbox-tabs" role="tablist" aria-label={t.groups}>
                  {GROUPS.map((g) => {
                    const count = items.filter((c) => groupOf(c) === g).length;
                    const all = summary.by_group?.[g] ?? count;
                    return (
                      <button className={group === g ? "active" : ""} role="tab" aria-selected={group === g} onClick={() => setChosen(g)} key={g}>
                        {t[`group_${g}`]}
                        <span>{all > count ? fill(t.nOfTotal, { n: count, total: all }) : count}</span>
                      </button>
                    );
                  })}
                </div>
                <div className="inbox-list-head">
                  <div>
                    <strong>{t[`group_${group}`]}</strong>
                    <span data-testid="shown-count">
                      {total > items.length
                        ? `${fill(t.items, { n: shown.length })} · ${fill(t.nOfTotal, { n: items.length, total })}`
                        : fill(t.items, { n: shown.length })}
                    </span>
                  </div>
                  <small>{t.priorityOrder}</small>
                </div>
                <div className="tabbed-case-list" role="tabpanel" aria-label={t[`group_${group}`]}>
                  {shown.map((card) => (
                    <a
                      className="tabbed-case-row"
                      key={card.key}
                      href={formatRoute({ page: "event", key: card.key, asOf, mode })}
                      data-row={card.key}
                    >
                      <span className="supplier-avatar" aria-hidden="true">
                        <Icon name={card.source === "predicted" ? "spark" : "mail"} size={15} />
                      </span>
                      <span className="tabbed-case-supplier">
                        <strong>{card.supplier}</strong>
                        <small>{[card.order_code, card.item, describe(card.item, descriptions)].filter(Boolean).join(" · ")}</small>
                      </span>
                      <span className="tabbed-case-summary">
                        <strong>{card.reason_line?.[lang] ?? t[card.action]}</strong>
                        <small>
                          {[
                            t[card.action],
                            fill(t.customerLinesLate, { n: card.customer_lines_hit }),
                            fill(t.prodOrdersHit, { n: card.prod_orders_hit }),
                            card.supplier_late_share === null ? null : fill(t.supplierLate, { pct: fmtPct(card.supplier_late_share, lang) }),
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </small>
                        <span className="row-marks">
                          <SourceBadge source={card.source} lang={lang} />
                          {card.estimated && <Est lang={lang} />}
                          {card.link_by_hand && <ByHandMark lang={lang} />}
                        </span>
                      </span>
                      <UrgencyBadge urgency={card.urgency} lang={lang} />
                      <span className="open-control">
                        {t.open}
                        <Icon name="arrow" size={14} />
                      </span>
                    </a>
                  ))}
                  {shown.length === 0 && (
                    <div className="board-empty">
                      <Icon name="check" />
                      <span>{t.nothing}</span>
                    </div>
                  )}
                </div>
              </section>
            </div>
          );
        })()}
    </>
  );
}
