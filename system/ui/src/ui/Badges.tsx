import type { Lang, Source, Urgency } from "../api/engine";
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

/** The email → PO link has medium or low confidence: the impact is shown, a person checks the link. */
export function ByHandMark({ lang }: { lang: Lang }) {
  return (
    <span className="by-hand-mark">
      <Icon name="search" size={11} />
      {ui[lang].byHand}
    </span>
  );
}
