/** Customer deliveries at risk (read-only, reverse direction). */
import type { AreaMessages } from "./common";

export const en = {
  "customers.title": "Customer deliveries",
  "customers.sentence.one": "{n} customer delivery depends on PO lines at risk.",
  "customers.sentence.other": "{n} customer deliveries depend on PO lines at risk.",
  "customers.dueSoon": "due in the next 5 wd",
  "customers.waitingLate": "waiting on a late or overdue line",
  "customers.empty": "No customer delivery depends on a PO line at risk",
  "customers.tableLabel": "Customer deliveries at risk",
  "customers.line.one": "customer line",
  "customers.line.other": "customer lines",
  "customers.col.due": "Customer due",
  "customers.col.customerLine": "Customer line",
  "customers.col.product": "Product",
  "customers.col.state": "Worst PO line",
  "customers.col.stateLabel": "Worst PO line state",
  "customers.col.gap": "Worst gap",
  "customers.col.lines": "PO lines at risk",
} as const;

export const it: AreaMessages<typeof en> = {
  "customers.title": "Consegne clienti",
  "customers.sentence.one": "{n} consegna cliente dipende da righe OdA a rischio.",
  "customers.sentence.other": "{n} consegne clienti dipendono da righe OdA a rischio.",
  "customers.dueSoon": "in consegna nei prossimi 5 gg lav.",
  "customers.waitingLate": "in attesa di una riga in ritardo o scaduta",
  "customers.empty": "Nessuna consegna cliente dipende da una riga OdA a rischio",
  "customers.tableLabel": "Consegne clienti a rischio",
  "customers.line.one": "riga cliente",
  "customers.line.other": "righe cliente",
  "customers.col.due": "Consegna cliente",
  "customers.col.customerLine": "Riga cliente",
  "customers.col.product": "Prodotto",
  "customers.col.state": "Riga OdA peggiore",
  "customers.col.stateLabel": "Stato della riga OdA peggiore",
  "customers.col.gap": "Scarto peggiore",
  "customers.col.lines": "Righe OdA a rischio",
};
