/** Shared words: engine enums, units, states and generic actions. */
export const en = {
  "common.dash": "—",
  "common.any": "Any",
  "common.all": "All",
  "common.clear": "Clear",
  "common.save": "Save",
  "common.close": "Close",
  "common.copy": "Copy",
  "common.copied": "Copied",
  "common.tryAgain": "Try again",
  "common.ourEstimate": "our estimate",
  "common.ourEstimateCap": "Our estimate",
  "common.qty": "qty",
  "common.today": "today",

  "unit.d": "d",
  "unit.wd": "wd",
  "unit.days.one": "{n} day",
  "unit.days.other": "{n} days",
  "rel.today": "today",
  "rel.in": "in {n} wd",
  "rel.ago": "{n} wd ago",
  "rel.was": "was {date}, now",
  "gap.late": "{n} working days late",
  "gap.early": "{n} working days early",

  "urgency.High": "High",
  "urgency.Medium": "Medium",
  "urgency.Low": "Low",

  "proposal.accept": "accept",
  "proposal.ask_partial": "ask partial",
  "proposal.chase_and_reconfirm_customers": "chase + reconfirm",
  "proposal.chase": "chase",

  "source.announced": "Announced",
  "source.predicted": "Predicted",
  "source.pLate": "Late probability {p}",

  "group.late": "Late",
  "group.confirmed": "Confirmed",
  "group.open_question": "Open question",

  "confidence.high": "high",
  "confidence.medium": "medium",
  "confidence.low": "low",

  "demandSource.as_built": "as built",
  "demandSource.bom": "BOM",

  "mode.announced": "Announced",
  "mode.with_slip": "With slip",

  "linkSource.mrp": "MRP pegging",
  "linkSource.as_built": "as built",
  "linkSource.bom": "BOM",
  "linkSource.none": "no customer link",
  "linkSource.already_shipped": "already shipped",

  "plannerAction.accept": "Accept",
  "plannerAction.edit": "Edit",
  "plannerAction.reject": "Reject",

  "state.ordered": "Ordered",
  "state.awaiting_confirmation": "Awaiting confirmation",
  "state.confirmed_on_time": "Confirmed on time",
  "state.confirmed_late": "Confirmed late",
  "state.at_risk": "At risk",
  "state.overdue": "Overdue",
  "state.shipped": "Shipped",
  "state.received": "Received",
  "state.cancelled": "Cancelled",

  "role.planner": "planner",
  "role.controller": "controller",
  "role.admin": "admin",
  "role.buyer": "buyer",
  "role.mrp_controller": "MRP controller",
  "role.sales": "sales",

  "margin.noCustomerLate": "no customer late",
  "margin.lateBy": "late by {days}",
  "margin.margin": "{days} margin",
} as const;

export type AreaMessages<T> = { readonly [K in keyof T]: string };

export const it: AreaMessages<typeof en> = {
  "common.dash": "—",
  "common.any": "Qualsiasi",
  "common.all": "Tutti",
  "common.clear": "Azzera",
  "common.save": "Salva",
  "common.close": "Chiudi",
  "common.copy": "Copia",
  "common.copied": "Copiato",
  "common.tryAgain": "Riprova",
  "common.ourEstimate": "nostra stima",
  "common.ourEstimateCap": "Nostra stima",
  "common.qty": "q.tà",
  "common.today": "oggi",

  "unit.d": "g",
  "unit.wd": "gg lav.",
  "unit.days.one": "{n} giorno",
  "unit.days.other": "{n} giorni",
  "rel.today": "oggi",
  "rel.in": "tra {n} gg lav.",
  "rel.ago": "{n} gg lav. fa",
  "rel.was": "era {date}, ora",
  "gap.late": "{n} giorni lavorativi di ritardo",
  "gap.early": "{n} giorni lavorativi di anticipo",

  "urgency.High": "Alta",
  "urgency.Medium": "Media",
  "urgency.Low": "Bassa",

  "proposal.accept": "accetta",
  "proposal.ask_partial": "chiedi parziale",
  "proposal.chase_and_reconfirm_customers": "sollecita + riconferma",
  "proposal.chase": "sollecita",

  "source.announced": "Annunciato",
  "source.predicted": "Previsto",
  "source.pLate": "Probabilità di ritardo {p}",

  "group.late": "In ritardo",
  "group.confirmed": "Confermato",
  "group.open_question": "Domanda aperta",

  "confidence.high": "alta",
  "confidence.medium": "media",
  "confidence.low": "bassa",

  "demandSource.as_built": "da distinta montata",
  "demandSource.bom": "da distinta base",

  "mode.announced": "Annunciata",
  "mode.with_slip": "Con slittamento",

  "linkSource.mrp": "pegging MRP",
  "linkSource.as_built": "da distinta montata",
  "linkSource.bom": "distinta base",
  "linkSource.none": "nessun legame cliente",
  "linkSource.already_shipped": "già spedito",

  "plannerAction.accept": "Accetta",
  "plannerAction.edit": "Modifica",
  "plannerAction.reject": "Rifiuta",

  "state.ordered": "Ordinato",
  "state.awaiting_confirmation": "In attesa di conferma",
  "state.confirmed_on_time": "Confermato in tempo",
  "state.confirmed_late": "Confermato in ritardo",
  "state.at_risk": "A rischio",
  "state.overdue": "Scaduto",
  "state.shipped": "Spedito",
  "state.received": "Ricevuto",
  "state.cancelled": "Annullato",

  "role.planner": "pianificatore",
  "role.controller": "controller MRP",
  "role.admin": "amministratore",
  "role.buyer": "buyer",
  "role.mrp_controller": "controller MRP",
  "role.sales": "commerciale",

  "margin.noCustomerLate": "nessun cliente in ritardo",
  "margin.lateBy": "in ritardo di {days}",
  "margin.margin": "margine {days}",
};
