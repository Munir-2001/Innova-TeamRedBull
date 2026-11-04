/** UI languages: Italian by default, English on the toggle (cookie, read by server components). */
export const LOCALES = ["it", "en"] as const;
export type Locale = (typeof LOCALES)[number];

export const DEFAULT_LOCALE: Locale = "it";
export const LOCALE_COOKIE = "innova_lang";
/** One year; the choice is a per-browser convenience, not a user setting. */
export const LOCALE_COOKIE_MAX_AGE = 31_536_000;

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}

/** The cookie value as a locale; anything else (missing, tampered) is the default, Italian. */
export function resolveLocale(raw: unknown): Locale {
  return isLocale(raw) ? raw : DEFAULT_LOCALE;
}

/** BCP 47 tag for Intl and `<html lang>`. */
export const INTL_LOCALE: Record<Locale, string> = { it: "it-IT", en: "en-GB" };
