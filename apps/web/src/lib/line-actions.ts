import type { LineLite } from "@/lib/api/schemas";
import { formatDate, formatNumber } from "@/lib/format";

/**
 * Generic follow-up text for a line that has no triggered draft yet. Facts come only from
 * the line; the tested per-trigger templates arrive with the engine (Phase 2–3).
 */
export function genericDraft(line: LineLite, language: "it" | "en", lastPromise: string | null) {
  const need = formatDate(line.need_date);
  const promise = lastPromise ? formatDate(lastPromise) : null;
  if (language === "it") {
    return {
      subject: `Ordine ${line.display} – articolo ${line.item.code}`,
      body: [
        "Buongiorno,",
        `per l'ordine ${line.display}, articolo ${line.item.code} (${formatNumber(line.qty, "it")} pz), la nostra data di fabbisogno è il ${need}.`,
        promise ? `L'ultima data che ci avete comunicato è il ${promise}.` : "Non abbiamo ancora ricevuto una vostra conferma.",
        "Potete confermarci la data di consegna o proporre una consegna parziale?",
        "Grazie,",
        "Ufficio Acquisti Innova",
      ].join("\n"),
    };
  }
  return {
    subject: `Order ${line.display} – item ${line.item.code}`,
    body: [
      "Hello,",
      `for order ${line.display}, item ${line.item.code} (${formatNumber(line.qty, "en")} pcs), our need date is ${need}.`,
      promise ? `The last date you gave us is ${promise}.` : "We have not received your confirmation yet.",
      "Could you confirm the delivery date or propose a partial delivery?",
      "Thank you,",
      "Innova Purchasing",
    ].join("\n"),
  };
}
