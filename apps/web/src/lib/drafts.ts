/** Pure helpers of the supplier draft on the delay event: language, copy text, mailto link. */
import { isLocale, type Locale } from "@/lib/i18n/config";

/** What the planner did with a draft (one audit row each; nothing is ever sent by the tool). */
export const DRAFT_USES = ["draft_copied", "draft_opened"] as const;
export type DraftUse = (typeof DRAFT_USES)[number];

export function isDraftUse(value: unknown): value is DraftUse {
  return typeof value === "string" && (DRAFT_USES as readonly string[]).includes(value);
}

/** Languages a supplier may have in `supplier_profile` (ISO 639-1). */
export const KNOWN_SUPPLIER_LANGUAGES = ["it", "en", "de", "fr", "es"] as const;

/**
 * The draft's first language: the supplier's when it is a draft language (it, en); English for
 * another known supplier language (de, fr, es: we write to them in English); else (unknown) the
 * UI language.
 */
export function defaultDraftLanguage(uiLocale: Locale, supplierLanguage?: string | null): Locale {
  if (isLocale(supplierLanguage)) return supplierLanguage;
  if ((KNOWN_SUPPLIER_LANGUAGES as readonly string[]).includes(supplierLanguage ?? "")) return "en";
  return uiLocale;
}

/** "EN" for the draft box's "lingua fornitore: EN"; null when the language is unknown. */
export function supplierLanguageCode(supplierLanguage?: string | null): string | null {
  return supplierLanguage && /^[a-z]{2}$/.test(supplierLanguage) ? supplierLanguage.toUpperCase() : null;
}

/** What Copy puts on the clipboard: the subject, a blank line, the body. */
export function draftText(subject: string, body: string): string {
  return `${subject}\n\n${body}`;
}

/**
 * `mailto:` with subject and body and no recipient (the contract has no supplier address):
 * the planner's mail app opens a new message to fill in and send by hand. Line breaks as CRLF.
 */
export function mailtoHref(subject: string, body: string): string {
  const crlf = body.replace(/\r?\n/g, "\r\n");
  return `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(crlf)}`;
}
