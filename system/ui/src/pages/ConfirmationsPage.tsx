import { Fragment, useState } from "react";

import { api } from "../api/client";
import type { ConfirmationAction, ConfirmationRow, ConfirmationSection, ConfirmationStatus, Lang, PromiseValue } from "../api/engine";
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

/** What the list shows: the server's status, else (an older agent) the section. */
export function statusOf(row: Pick<ConfirmationRow, "section" | "status">): ConfirmationStatus {
  return row.status ?? row.section;
}

/** The planner's buttons on a document (the server decides again and refuses what does not apply). */
export function actionsOf(row: Pick<ConfirmationRow, "section" | "status" | "can_record">): ConfirmationAction[] {
  const status = statusOf(row);
  if (status === "confirmed_auto" || status === "confirmed_planner" || status === "ignored") return ["undo"];
  const out: ConfirmationAction[] = row.can_record ? ["record"] : [];
  if (status === "to_check") out.push("ignore");
  return out;
}

const STATUS_LOOK: Record<ConfirmationStatus, { tone: "safe" | "late"; icon: string }> = {
  confirmed_auto: { tone: "safe", icon: "check" },
  confirmed_planner: { tone: "safe", icon: "check" },
  matched: { tone: "safe", icon: "check" },
  mismatched: { tone: "late", icon: "clock" },
  to_check: { tone: "late", icon: "search" },
  ignored: { tone: "safe", icon: "close" },
};

function fieldText(field: string, lang: Lang): string {
  return label(lang, `confField_${field}`, "confField_line");
}

/** One PO line's confirmed values: "line 1 · 1,200 pcs · 10 Mar 2025". */
export function valueText(value: PromiseValue, lang: Lang): string {
  const t = ui[lang];
  return [
    fill(t.confValueLine, { n: value.line_no }),
    value.confirmed_qty !== null && fill(t.confValueQty, { qty: fmtNum(value.confirmed_qty, lang, Number.isInteger(value.confirmed_qty) ? 0 : 3) }),
    value.confirmed_date && fmtDay(value.confirmed_date, lang),
    (value.deliveries ?? 0) > 1 && fill(t.confValueDeliveries, { n: value.deliveries ?? 0 }),
  ]
    .filter(Boolean)
    .join(" · ");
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

/** The recorded promise of a confirmed document, one PO line per entry. */
function RecordedLines({ row, lang }: { row: ConfirmationRow; lang: Lang }) {
  const lines = row.recorded?.state === "confirmed" ? row.recorded.lines : [];
  if (lines.length === 0) return null;
  return (
    <p className="conf-recorded" data-testid="recorded">
      <strong>{ui[lang].confRecordedLines}:</strong> {lines.map((v) => valueText(v, lang)).join("; ")}
    </p>
  );
}

/** "Record supplier's values": the values the server would write, a reason (required to check), confirm. */
function RecordPanel({ row, lang, busy, onRecord, onCancel }: { row: ConfirmationRow; lang: Lang; busy: boolean; onRecord: (reason: string) => void; onCancel: () => void }) {
  const t = ui[lang];
  const [reason, setReason] = useState("");
  const needsReason = row.section === "to_check";
  const missing = needsReason && reason.trim() === "";
  return (
    <div className="decision-box conf-record" aria-label={t.confRecordTitle} role="group">
      <strong>{t.confRecordTitle}</strong>
      <ul className="line-delays">
        {(row.values ?? []).map((v) => (
          <li key={v.line_no}>{valueText(v, lang)}</li>
        ))}
      </ul>
      <p className="table-foot">{t.confRecordNote}</p>
      <label className="decision-reason">
        <span>{needsReason ? t.confReasonLabel : t.confReasonOptional}</span>
        <textarea value={reason} maxLength={500} required={needsReason} onChange={(event) => setReason(event.target.value)} />
      </label>
      {missing && <small data-testid="reason-needed">{t.confReasonNeeded}</small>}
      <div className="draft-actions">
        <button className="send-button" disabled={busy || missing} onClick={() => onRecord(reason.trim())}>
          <Icon name="check" size={15} />
          {t.confRecordConfirm}
        </button>
        <button onClick={onCancel} disabled={busy}>
          <Icon name="close" size={15} />
          {t.confCancel}
        </button>
      </div>
    </div>
  );
}

type Opened = { id: string; panel: "reply" | "record" } | null;

/**
 * The Confirmations list (#53): each supplier order confirmation compared with its PO by the
 * nightly check (`/api/ui/confirmations`), in three tabs: Mismatched, To check, Matched. The
 * verdicts are the server's; this page only sorts them into tabs and names the fields.
 *
 * The confirmation flow (30 Nov 2026): each row's status (confirmed automatically or by a
 * planner, differs, to check, ignored) and, for a planner who may act, "Record supplier's
 * values", "Not a confirmation / ignore" and "Undo". Every action is saved by the server in its
 * own table with an audit row; nothing is sent and the ERP is not changed.
 */
export function ConfirmationsPage({ me, lang, asOf, route, notify }: PageProps) {
  const t = ui[lang];
  const list = useLoad(`confirmations|${asOf}`, () => api.confirmations(asOf));
  const isNew = useNewEmails("confirmations", asOf);
  const [chosen, setChosen] = useState<ConfirmationSection | null>(null);
  // the row whose reply (each opening runs the email agent) or record form is open: one at a time
  const [opened, setOpened] = useState<Opened>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const canAct = me.capabilities.includes("act_on_events");
  const lastDay = me.last_complete_day ?? me.max_as_of;
  const toggle = (id: string, panel: "reply" | "record") => setOpened(opened?.id === id && opened.panel === panel ? null : { id, panel });

  const act = (row: ConfirmationRow, action: ConfirmationAction, reason = "") => {
    setBusy(row.id);
    api.confirmationAction(asOf, row.id, action, reason ? { reason } : {}).then(
      (done) => {
        setBusy(null);
        setOpened(null);
        notify(done.changed ? t[`confDone_${action}`] : t.confNoChange);
        list.reload();
      },
      () => {
        setBusy(null);
        notify(t.confActionFailed);
      },
    );
  };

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
          const { counts, items, not_confirmation, status_counts } = list.data;
          // the first tab with something in it, unless the planner chose one
          const active = chosen ?? SECTIONS.find((s) => counts[s.id] > 0)?.id ?? "mismatched";
          const rows = items.filter((row) => row.section === active);
          const colSpan = canAct ? 7 : 5;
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
              {status_counts && (
                <p className="table-foot" data-testid="status-counts">
                  {fill(t.confStatusCounts, { auto: fmtNum(status_counts.confirmed_auto, lang), planner: fmtNum(status_counts.confirmed_planner, lang), ignored: fmtNum(status_counts.ignored, lang) })}
                </p>
              )}
              {list.data.auto_record === false && <p className="table-foot">{t.confAutoOff}</p>}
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
                            {canAct && <th scope="col">{t.confColActions}</th>}
                            {canAct && <th scope="col">{t.confColReply}</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((row) => {
                            const status = statusOf(row);
                            const look = STATUS_LOOK[status];
                            const isOpen = (panel: "reply" | "record") => opened?.id === row.id && opened.panel === panel;
                            return (
                              <Fragment key={row.id}>
                                <tr data-row={row.id} data-section={row.section} data-status={status}>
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
                                    <RecordedLines row={row} lang={lang} />
                                  </td>
                                  <td>
                                    <span className={`outcome ${look.tone}`} data-testid="status-chip">
                                      <Icon name={look.icon} size={13} />
                                      {t[`confStatus_${status}`]}
                                    </span>
                                    {row.fields.length > 0 && <small>{row.fields.map((f) => fieldText(f, lang)).join(" · ")}</small>}
                                  </td>
                                  {canAct && (
                                    <td>
                                      {actionsOf(row).map((action) =>
                                        action === "record" ? (
                                          <button key={action} className="state-action" aria-expanded={isOpen("record")} disabled={busy === row.id} onClick={() => toggle(row.id, "record")}>
                                            <Icon name="check" size={14} />
                                            {t.confRecord}
                                          </button>
                                        ) : (
                                          <button key={action} className="state-action" disabled={busy === row.id} onClick={() => act(row, action)}>
                                            <Icon name={action === "undo" ? "arrow" : "close"} size={14} />
                                            {action === "undo" ? t.confUndo : t.confIgnore}
                                          </button>
                                        ),
                                      )}
                                      {status !== "confirmed_auto" && status !== "confirmed_planner" && status !== "ignored" && !row.can_record && row.section !== "to_check" && <small>{t.confNothingToRecord}</small>}
                                    </td>
                                  )}
                                  {canAct && (
                                    <td>
                                      {hasReply(row) && (
                                        <button className="state-action" aria-expanded={isOpen("reply")} onClick={() => toggle(row.id, "reply")}>
                                          <Icon name="pen" size={14} />
                                          {isOpen("reply") ? t.replyHide : t.replyShow}
                                        </button>
                                      )}
                                    </td>
                                  )}
                                </tr>
                                {isOpen("reply") && (
                                  <tr className="reply-row" data-reply-for={row.id}>
                                    <td colSpan={colSpan}>
                                      <ReplyPanel id={row.id} asOf={asOf} lang={lang} notify={notify} canAct={canAct} />
                                    </td>
                                  </tr>
                                )}
                                {isOpen("record") && (
                                  <tr className="reply-row" data-record-for={row.id}>
                                    <td colSpan={colSpan}>
                                      <RecordPanel row={row} lang={lang} busy={busy === row.id} onRecord={(reason) => act(row, "record", reason)} onCancel={() => setOpened(null)} />
                                    </td>
                                  </tr>
                                )}
                              </Fragment>
                            );
                          })}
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
