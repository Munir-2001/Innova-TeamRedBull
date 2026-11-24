import type { Bi, Lang, Priority, Urgency } from "./api/types";

// Iadi's labels of her pages (the engine-side labels are in ./labels.ts). The made-up planner,
// the demo's Time pass / Reset and the confirmation pages' labels are not part of the live app.
export type Page = "followup" | "risk" | "suppliers" | "customers" | "settings";

export const ui = {
  en: {
    welcome: "Welcome back, {name}.",
    subtitle: "Supplier control",
    description: "Review supplier messages and recommended actions.",
    followup: "Supplier follow-up",
    risk: "Orders at risk",
    suppliers: "Supplier analysis",
    search: "Search suppliers, orders or items",
    todo: "To do",
    waiting: "Waiting",
    resolved: "Resolved",
    status: "Status",
    why: "Why",
    email: "Email",
    impact: "Impact",
    response: "Suggested response",
    edit: "Edit",
    sent: "Mark as sent",
    thread: "Email thread",
    decision: "Decision made",
    original: "Original",
    translated: "Translated",
    close: "Close",
    open: "Open",
    logout: "Log out",
    textSize: "Text size",
    smaller: "Smaller text",
    bigger: "Bigger text",
    darkMode: "Use dark mode",
    lightMode: "Use light mode",
    toggleNav: "Show or hide the menu",
  },
  it: {
    welcome: "Bentornato, {name}.",
    subtitle: "Controllo fornitori",
    description: "Esamina i messaggi dei fornitori e le azioni consigliate.",
    followup: "Follow-up fornitori",
    risk: "Ordini a rischio",
    suppliers: "Analisi fornitori",
    search: "Cerca fornitori, ordini o articoli",
    todo: "Da fare",
    waiting: "In attesa",
    resolved: "Risolti",
    status: "Stato",
    why: "Perché",
    email: "Email",
    impact: "Impatto",
    response: "Risposta suggerita",
    edit: "Modifica",
    sent: "Segna come inviata",
    thread: "Conversazione email",
    decision: "Decisione presa",
    original: "Originale",
    translated: "Tradotta",
    close: "Chiudi",
    open: "Apri",
    logout: "Esci",
    textSize: "Dimensione testo",
    smaller: "Testo più piccolo",
    bigger: "Testo più grande",
    darkMode: "Usa il tema scuro",
    lightMode: "Usa il tema chiaro",
    toggleNav: "Mostra o nascondi il menu",
  },
} satisfies Record<Lang, Record<string, string>>;

// ------------------------------------------------------------------ urgency (one scale for the whole app)

export const URGENCY: Record<Urgency, { label: Bi; short: Bi; def: Bi }> = {
  critical: {
    label: { en: "Critical", it: "Critica" },
    short: { en: "Act today, by phone", it: "Agisci oggi, al telefono" },
    def: {
      en: "The supplier has said it cannot meet the agreed date, and production will stop or customer orders will be late. Call the supplier today.",
      it: "Il fornitore ha detto che non può rispettare la data concordata, e la produzione si ferma o gli ordini cliente arrivano in ritardo. Chiama il fornitore oggi.",
    },
  },
  high: {
    label: { en: "High", it: "Alta" },
    short: { en: "Reply the same day", it: "Rispondi in giornata" },
    def: {
      en: "A customer order would be late if nothing changes, or the confirmation does not match what was agreed, but the supplier has not ruled out a fix. Reply the same day and ask for the agreed terms.",
      it: "Un ordine cliente slitterebbe se non cambia nulla, oppure la conferma non corrisponde a quanto concordato, ma il fornitore non ha escluso una soluzione. Rispondi in giornata e chiedi le condizioni concordate.",
    },
  },
  medium: {
    label: { en: "Medium", it: "Media" },
    short: { en: "Get a firm date", it: "Ottieni una data ferma" },
    def: {
      en: "Production is affected or the buffer is almost used up, but customer dates still hold. Accept if needed, and get a firm date in writing.",
      it: "La produzione è toccata o il buffer è quasi finito, ma le date cliente reggono. Accetta se serve, e ottieni una data ferma per iscritto.",
    },
  },
  low: {
    label: { en: "Low", it: "Bassa" },
    short: { en: "For the record", it: "Per il registro" },
    def: {
      en: "Stock and buffer days absorb the change, or the issue has been corrected. No customer impact; kept for the record.",
      it: "Giacenza e giorni di buffer assorbono la variazione, oppure il problema è stato corretto. Nessun impatto sui clienti; resta come registro.",
    },
  },
};

/** Supplier follow-up shows "high" as "Urgent". */
export const PRIORITY_LABEL: Record<Priority, Bi> = {
  high: { en: "Urgent", it: "Urgente" },
  medium: { en: "Medium", it: "Media" },
  low: { en: "Low", it: "Bassa" },
};
