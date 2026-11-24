/** UI languages: Italian by default, English on the toggle (cookie `innova_lang`, set by system/ui). */
export const LOCALES = ["it", "en"] as const;
export type Locale = (typeof LOCALES)[number];

export const DEFAULT_LOCALE: Locale = "it";
export const LOCALE_COOKIE = "innova_lang";

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}

/** The cookie value as a locale; anything else (missing, tampered) is the default, Italian. */
export function resolveLocale(raw: unknown): Locale {
  return isLocale(raw) ? raw : DEFAULT_LOCALE;
}
