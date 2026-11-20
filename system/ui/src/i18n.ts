export type Lang = "en" | "it";

export const ui = {
  en: {
    subtitle: "Supplier control",
    description: "Review supplier delays, production exposure, and recommended actions.",
    today: "Today",
    risk: "Orders at risk",
    nothing: "Nothing here",
    menu: "Toggle navigation",
    language: "Language",
    riskDescription: "Purchase-order lines that may affect production or customer commitments.",
    riskKicker: "Production exposure",
  },
  it: {
    subtitle: "Controllo fornitori",
    description: "Esamina ritardi dei fornitori, impatto sulla produzione e azioni consigliate.",
    today: "Oggi",
    risk: "Ordini a rischio",
    nothing: "Nessun elemento",
    menu: "Apri o chiudi la navigazione",
    language: "Lingua",
    riskDescription: "Righe d’ordine che possono influire su produzione o impegni cliente.",
    riskKicker: "Esposizione produzione",
  },
} as const;

export type UiKey = keyof (typeof ui)["en"];
