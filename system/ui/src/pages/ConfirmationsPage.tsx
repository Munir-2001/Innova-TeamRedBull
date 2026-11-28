import { Fragment, useState } from "react";

import { api } from "../api/client";
import type { ConfirmationRow, ConfirmationSection, Lang } from "../api/engine";
import { useLoad } from "../api/useLoad";
import { useNewEmails } from "../api/useNewEmails";
import { fill, fmtDay, fmtNum } from "../format";
import { ui, type UiKey } from "../labels";
import { Icon } from "../ui/Icon";
import { NewMark } from "../ui/NewMark";
import { ErrorState, Loading } from "../ui/States";
import { ReplyPanel } from "./ConfirmationReply";
import type { PageProps } from "./props";

const SECTIONS: { id: ConfirmationSection; tone: string; icon: string }[] = [
  { id: "mismatched", tone: "red", icon: "clock" },
  { id: "to_check", tone: "amber", icon: "search" },
  { id: "matched", tone: "blue", icon: "check" },
];

function label(lang: Lang, key: string, fallback: UiKey): string {
  const t = ui[lang] as Record<string, string>;
  return t[key] ?? t[fallback];
}

/** Why a document was not compared, in words; the code stays the server's. */
export function reasonText(row: Pick<ConfirmationRow, "reason" | "verdict">, lang: Lang): string {
  if (!row.reason && row.verdict === "not_checked") return ui[lang].confReason_not_checked;
  if (!row.reason && row.verdict === "to_check") return ui[lang].confReason_to_check;
  if (row.reason?.startsWith("reading_")) return ui[lang].confReason_reading;
  return label(lang, `confReason_${row.reason ?? ""}`, "confReason_other");
}

/** `to_check` reasons the supplier can settle by naming the order (the server's reply plan agrees). */
const ASK_WHICH_ORDER = new Set(["po_ref_unclear", "po_ambiguous", "po_other_supplier"]);

/** A row with something to ask the supplier: mismatched, or an order the supplier can name. */
export function hasReply(row: Pick<ConfirmationRow, "section" | "reason">): boolean {
  return row.section === "mismatched" || (row.section === "to_check" && ASK_WHICH_ORDER.has(row.reason ?? ""));
}

function fieldText(field: string, lang: Lang): string {
  return label(lang, `confField_${field}`, "confField_line");
}

function Differences({ row, lang }: { row: ConfirmationRow; lang: Lang }) {
  const t = ui[lang];
  if (row.section === "matched") return <small>{fill(t.confAllMatch, { n: fmtNum(row.n_ok ?? 0, lang) })}</small>;
  if (row.section === "to_check") return <small data-testid="reason">{reasonText(row, lang)}</small>;
  return (
    <ul className="line-delays conf-differences">
      {row.differences.map((d, i) => (
        <li key={`${d.kind}-${i}`} data-field={d.field}>
          <strong>{fieldText(d.field, lang)}</strong>{" "}
          {d.po_line_no.length > 0 && <small>{fill(t.confLines, { n: d.po_line_no.join(", ") })}</small>}{" "}
          {d.field === "po" ? (
            <span>{t.confPoNotFound}</span>
          ) : (
            <span>
              {d.po_value || "—"} → <b>{d.confirmed_value || "—"}</b>
            </span>
          )}
          {d.days_late !== null && d.days_late > 0 && <small> · {fill(t.confDaysLate, { n: fmtNum(d.days_late, lang) })}</small>}
        </li>
      ))}
    </ul>
  );
}

/**
 * The Confirmations list (#53): each supplier order confirmation compared with its PO by the
 * nightly check (`/api/ui/confirmations`), in three tabs: Mismatched, To check, Matched. The
 * verdicts are the server's; this page only sorts them into tabs and names the fields.
 */
export function ConfirmationsPage({ me, lang, asOf, route, notify }: PageProps) {
  const t = ui[lang];
  const list = useLoad(`confirmations|${asOf}`, () => api.confirmations(asOf));
  const isNew = useNewEmails("confirmations", asOf);
  const [chosen, setChosen] = useState<ConfirmationSection | null>(null);
  // the row whose suggested reply is open (one at a time: each opening runs the email agent)
  const [opened, setOpened] = useState<string | null>(null);
  const canAct = me.capabilities.includes("act_on_events");
  const lastDay = me.last_complete_day ?? me.max_as_of;

  return (
    <div className="risk-page confirmations-page">
      <section className="welcome">
        <div>
          <span className="page-kicker">{t.confKicker}</span>
          <h1>{t.confirmations}</h1>
          <p>{t.confDescription}</p>
        </div>
      </section>
      {list.state === "loading" && <Loading lang={lang} />}
      {list.state === "error" && <ErrorState code={list.code} lang={lang} lastDay={lastDay} route={route} onRetry={list.reload} />}
      {list.state === "ok" && !list.data.available && (
        <div className="board-empty" data-testid="no-store">
          <Icon name="clipboard" />
          <span>{t.confNoStore}</span>
        </div>
      )}
      {list.state === "ok" &&
        list.data.available &&
        (() => {
          const { counts, items, not_confirmation } = list.data;
          // the first tab with something in it, unless the planner chose one
          const active = chosen ?? SECTIONS.find((s) => counts[s.id] > 0)?.id ?? "mismatched";
          const rows = items.filter((row) => row.section === active);
          return (
            <>
              <section className="metric-row" aria-label={t.confKicker}>
                {SECTIONS.map((s) => (
                  <div key={s.id} data-tile={s.id}>
                    <span className={`metric-icon ${s.tone}`} aria-hidden="true">
                      <Icon name={s.icon} />
                    </span>
                    <p>
                      <b>{fmtNum(counts[s.id], lang)}</b>
                      <small>{t[`conf_${s.id}`]}</small>
                    </p>
                  </div>
                ))}
              </section>
              <section className="table-card">
                <div className="inbox-tabs" role="tablist" aria-label={t.confSections}>
                  {SECTIONS.map((s) => (
                    <button key={s.id} role="tab" className={active === s.id ? "active" : ""} aria-selected={active === s.id} onClick={() => setChosen(s.id)}>
                      {t[`conf_${s.id}`]}
                      <span>{counts[s.id]}</span>
                    </button>
                  ))}
                </div>
                <div role="tabpanel" aria-label={t[`conf_${active}`]}>
                  {rows.length === 0 ? (
                    <div className="board-empty" data-testid="empty-tab">
                      <Icon name="check" />
                      <span>{fill(t.confEmpty, { date: fmtDay(asOf, lang) })}</span>
                    </div>
                  ) : (
                    // the wide table scrolls sideways: a keyboard user must be able to reach it (axe scrollable-region-focusable)
                    <div className="risk-table" role="region" aria-label={t[`conf_${active}`]} tabIndex={0}>
                      <table className="risk-grid confirmation-grid">
                        <thead>
                          <tr>
                            <th scope="col">{t.confColPo}</th>
                            <th scope="col">{t.confColSupplier}</th>
                            <th scope="col">{t.confColReceived}</th>
                            <th scope="col">{t.confColDifferences}</th>
                            <th scope="col">{t.confColStatus}</th>
                            {canAct && <th scope="col">{t.confColReply}</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((row) => (
                            <Fragment key={row.id}>
                              <tr data-row={row.id} data-section={row.section}>
                                <th scope="row">
                                  <strong>{row.po_number ?? "—"}</strong>
                                  {/* the row id is `email_id:document` */}
                                  {isNew(row.id.split(":")[0] ?? "") && <NewMark lang={lang} />}
                                </th>
                                <td>{row.supplier ?? "—"}</td>
                                <td>{fmtDay(row.sent_date, lang)}</td>
                                <td>
                                  <Differences row={row} lang={lang} />
                                  {row.section !== "to_check" && (row.n_unknown ?? 0) > 0 && <small>{fill(t.confNotCompared, { n: fmtNum(row.n_unknown ?? 0, lang) })}</small>}
                                </td>
                                <td>
                                  <span className={`outcome ${row.section === "matched" ? "safe" : "late"}`}>
                                    <Icon name={row.section === "matched" ? "check" : row.section === "mismatched" ? "clock" : "search"} size={13} />
                                    {t[`conf_${row.section}`]}
                                  </span>
                                  {row.fields.length > 0 && <small>{row.fields.map((f) => fieldText(f, lang)).join(" · ")}</small>}
                                </td>
                                {canAct && (
                                  <td>
                                    {hasReply(row) && (
                                      <button className="state-action" aria-expanded={opened === row.id} onClick={() => setOpened(opened === row.id ? null : row.id)}>
                                        <Icon name="pen" size={14} />
                                        {opened === row.id ? t.replyHide : t.replyShow}
                                      </button>
                                    )}
                                  </td>
                                )}
                              </tr>
                              {opened === row.id && (
                                <tr className="reply-row" data-reply-for={row.id}>
                                  <td colSpan={6}>
                                    <ReplyPanel id={row.id} asOf={asOf} lang={lang} notify={notify} canAct={canAct} />
                                  </td>
                                </tr>
                              )}
                            </Fragment>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
                {not_confirmation > 0 && <p className="table-foot">{fill(t.confNotConfirmation, { n: not_confirmation })}</p>}
              </section>
            </>
          );
        })()}
    </div>
  );
}
