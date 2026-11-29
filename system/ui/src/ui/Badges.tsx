import type { Lang, Source, Urgency } from "../api/engine";
import { reasonOf, type UncertaintyFlag } from "../api/uncertainty";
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
