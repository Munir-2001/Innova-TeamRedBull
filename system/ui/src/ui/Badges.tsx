import type { Lang, PromiseMark, Source, Urgency } from "../api/engine";
import { reasonOf, type UncertaintyFlag } from "../api/uncertainty";
import { fill, fmtDay } from "../format";
import { ui } from "../labels";
import { Icon } from "./Icon";

/** The urgency as text and colour (never colour alone). */
export function UrgencyBadge({ urgency, lang }: { urgency: Urgency; lang: Lang }) {
  return (
    <span className={`priority-badge ${urgency.toLowerCase()}`}>
      <i />
      <span className="sr-only">{ui[lang].urgency}: </span>
      {ui[lang][urgency]}
    </span>
  );
}

/** Announced by a supplier email, or predicted by the risk model. */
export function SourceBadge({ source, lang }: { source: Source; lang: Lang }) {
  return (
    <b className={`source-badge ${source === "predicted" ? "model" : "email"}`}>
      <Icon name={source === "predicted" ? "spark" : "mail"} size={13} />
      {ui[lang][source]}
    </b>
  );
}

/** The engine's uncertainty flags: "uncertain" and the first one-line reason (all of them in the
 * tooltip and for screen readers). Nothing when there is no flag. */
export function UncertainMark({ flags, lang }: { flags: readonly UncertaintyFlag[]; lang: Lang }) {
  if (flags.length === 0) return null;
  const reasons = flags.map((f) => reasonOf(f)[lang]);
  const more = reasons.length > 1 ? ` (+${reasons.length - 1})` : "";
  return (
    <span className="uncertain-mark" title={reasons.join("\n")} data-flags={flags.join(",")}>
      <Icon name="alert" size={11} />
      <span>
        {ui[lang].uncertain}: {reasons[0]}
        {more}
      </span>
      {reasons.length > 1 && <span className="sr-only">. {reasons.slice(1).join(". ")}</span>}
    </span>
  );
}

/** The email → PO link has medium or low confidence: the impact is shown, a person checks the link. */
export function ByHandMark({ lang }: { lang: Lang }) {
  return (
    <span className="by-hand-mark">
      <Icon name="search" size={11} />
      {ui[lang].byHand}
    </span>
  );
}

/**
 * The PO line's recorded confirmed promise (30 Nov 2026): "From confirmation" on the delay case
 * made from it, else "Confirmed by the supplier" with the date (a later date says so). Nothing
 * without a promise.
 */
export function PromiseBadge({ promise, lang }: { promise: PromiseMark | null | undefined; lang: Lang }) {
  if (!promise) return null;
  const t = ui[lang];
  const day = fmtDay(promise.confirmed_date, lang);
  const by = promise.source === "auto" ? t.promiseByAuto : t.promiseByPlanner;
  if (promise.case) {
    return (
      <b className="source-badge email confirmation" data-promise="case" title={fill(t.promiseCaseWhy, { date: day, by })}>
        <Icon name="clipboard" size={13} />
        {t.fromConfirmation}
      </b>
    );
  }
  return (
    <span className={`outcome ${promise.late ? "late" : "safe"}`} data-promise={promise.late ? "late" : "on_time"} title={by}>
      <Icon name={promise.late ? "clock" : "check"} size={13} />
      {fill(promise.late ? t.promiseLate : t.promiseOnTime, { date: day })}
    </span>
  );
}
