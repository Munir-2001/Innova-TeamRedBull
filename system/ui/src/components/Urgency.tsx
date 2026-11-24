// Shared urgency pieces: the badge, the "High → Low" path, and the legend that explains each level.
import { useState } from "react";
import type { Lang, Priority, Urgency } from "../api/types";
import { PRIORITY_LABEL, URGENCY } from "../i18n";
import { Icon } from "../ui/Icon";

export function UrgencyBadge({ level, lang, priority = false }: { level: Urgency; lang: Lang; priority?: boolean }) {
  const label = priority && level !== "critical" ? PRIORITY_LABEL[level as Priority][lang] : URGENCY[level].label[lang];
  return (
    <span className={`urgency-badge u-${level}`}>
      <i />
      {label}
    </span>
  );
}

/** "High → Low" (or "Urgent → Medium" in follow-up). */
export function UrgencyPath({ steps, lang, priority = false }: { steps: Urgency[]; lang: Lang; priority?: boolean }) {
  return (
    <span className="urgency-path">
      {steps.map((s, i) => (
        <span key={`${s}-${i}`} className={i < steps.length - 1 ? "was" : ""}>
          {i > 0 && <Icon name="arrow" size={12} />}
          <UrgencyBadge level={s} lang={lang} priority={priority} />
        </span>
      ))}
    </span>
  );
}

export function UrgencyLegend({ lang, priority = false, defaultOpen = false }: { lang: Lang; priority?: boolean; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const en = lang === "en";
  const levels: Urgency[] = priority ? ["high", "medium", "low"] : ["critical", "high", "medium", "low"];
  return (
    <section className={`urgency-legend ${open ? "open" : ""}`}>
      <button className="urgency-legend-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
        <Icon name="alert" size={15} />
        <span>
          <strong>{en ? "What the urgency levels mean" : "Cosa significano i livelli di urgenza"}</strong>
          <small>
            {priority
              ? en
                ? "Urgent, Medium and Low, and what sets them"
                : "Urgente, Media e Bassa, e cosa li determina"
              : en
                ? "Critical vs High, and when each one applies"
                : "Critica e Alta a confronto, e quando si applicano"}
          </small>
        </span>
        <Icon name={open ? "up" : "down"} size={14} />
      </button>
      {open && (
        <div className="urgency-legend-grid">
          {levels.map((l) => (
            <div key={l} className={`u-${l}`}>
              <UrgencyBadge level={l} lang={lang} priority={priority} />
              <b>{URGENCY[l].short[lang]}</b>
              <p>{URGENCY[l].def[lang]}</p>
            </div>
          ))}
          {!priority && (
            <p className="urgency-legend-note">
              {en
                ? "High vs Critical: both put production or customers at risk. High means the problem can still be fixed by the supplier (a wrong date on a confirmation, a request we can refuse). Critical means the supplier has told us it cannot deliver as agreed, so the damage is certain unless we escalate."
                : "Alta e Critica: entrambe mettono a rischio produzione o clienti. Alta significa che il fornitore può ancora risolvere (una data sbagliata in conferma, una richiesta che possiamo rifiutare). Critica significa che il fornitore ci ha detto che non può consegnare come concordato, quindi il danno è certo a meno di un'escalation."}
            </p>
          )}
          {priority && (
            <p className="urgency-legend-note">
              {en
                ? "Urgent is the same as High in the rest of the app. Stock on hand and production buffer days decide the level: if they absorb the delay, urgency goes down; if a customer order would ship late, it is Urgent."
                : "Urgente equivale ad Alta nel resto dell'app. Giacenza e giorni di buffer di produzione decidono il livello: se assorbono il ritardo l'urgenza scende; se un ordine cliente partirebbe in ritardo è Urgente."}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
