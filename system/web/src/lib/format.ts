/**
 * Every date and number shown in the UI goes through here (one module, one place per rule):
 * - dates are dd/mm/yyyy in both languages (business dates carry no time);
 * - numbers use the UI language's separators: Italian 1.234,5, English 1,234.5.
 */
import { INTL_LOCALE, type Locale } from "@/lib/i18n/config";
import { translate, translatePlural } from "@/lib/i18n/translate";
import { parseDate, workingDaysBetween } from "@/lib/workdays";

const ROME = "Europe/Rome";

type NumberOptions = { minDigits?: number; maxDigits?: number };

const numberFormats = new Map<string, Intl.NumberFormat>();

function numberFormat(locale: Locale, minDigits: number, maxDigits: number): Intl.NumberFormat {
  const key = `${locale}|${minDigits}|${maxDigits}`;
  let format = numberFormats.get(key);
  if (!format) {
    // "always": Italian groups 4-digit numbers too (1.234), as the planners write them
    const options = { minimumFractionDigits: minDigits, maximumFractionDigits: maxDigits, useGrouping: "always" };
    format = new Intl.NumberFormat(INTL_LOCALE[locale], options as Intl.NumberFormatOptions);
    numberFormats.set(key, format);
  }
  return format;
}

/** 1234.5 → "1.234,5" (it) / "1,234.5" (en); at most 2 decimals unless asked otherwise. */
export function formatNumber(value: number, locale: Locale, { minDigits = 0, maxDigits = 2 }: NumberOptions = {}): string {
  return numberFormat(locale, minDigits, Math.max(minDigits, maxDigits)).format(value);
}

/** Fixed decimals: priority 1.5 → "1,50" (it) / "1.50" (en). */
export function formatFixed(value: number, locale: Locale, digits: number): string {
  return formatNumber(value, locale, { minDigits: digits, maxDigits: digits });
}

/** Euro amount with cents and the UI language's separators: "1.234,50 €" (it) / "1,234.50 €" (en). */
export function formatEuro(value: number, locale: Locale): string {
  return `${formatFixed(value, locale, 2)} €`;
}

/** 0.42 → "42%". */
export function formatPercent(p: number, locale: Locale): string {
  return `${formatNumber(Math.round(p * 100), locale)}%`;
}

/** Days with a sign; whole numbers stay whole ("−3 g", "+1,5 g" in Italian; "−3 d" in English). */
export function formatSignedDays(days: number, locale: Locale): string {
  const unit = translate(locale, "unit.d");
  if (days === 0) return `0 ${unit}`;
  return `${days < 0 ? "−" : "+"}${formatNumber(Math.abs(days), locale, { maxDigits: 1 })} ${unit}`;
}

/** "3 days" / "1 giorno" with the locale's decimals. */
export function formatDayCount(days: number, locale: Locale): string {
  return translatePlural(locale, "unit.days", days, { n: formatNumber(days, locale, { maxDigits: 1 }) });
}

// ---------------------------------------------------------------- dates
/** "2025-06-30" (or an ISO date-time) → "30/06/2025", in every language. */
export function formatDate(iso: string): string {
  const [year, month, day] = iso.slice(0, 10).split("-");
  return `${day}/${month}/${year}`;
}

const dateTimeFormats = new Map<string, Intl.DateTimeFormat>();

function dateTimeFormat(locale: Locale, kind: "weekday" | "weekdayShort" | "time"): Intl.DateTimeFormat {
  const key = `${locale}|${kind}`;
  let format = dateTimeFormats.get(key);
  if (!format) {
    const options: Intl.DateTimeFormatOptions =
      kind === "time"
        ? { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: ROME }
        : { weekday: kind === "weekday" ? "long" : "short", timeZone: "UTC" };
    format = new Intl.DateTimeFormat(INTL_LOCALE[locale], options);
    dateTimeFormats.set(key, format);
  }
  return format;
}

/** A timestamp's time in Italy: "14:05". */
export function formatTime(isoDateTime: string, locale: Locale): string {
  return dateTimeFormat(locale, "time").format(new Date(isoDateTime));
}

/** A timestamp in Italy: "30/06/2025 14:05". */
export function formatDateTime(isoDateTime: string, locale: Locale): string {
  const date = new Date(isoDateTime);
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: ROME, year: "numeric", month: "2-digit", day: "2-digit" }).format(date);
  return `${formatDate(day)} ${formatTime(isoDateTime, locale)}`;
}

/** "lunedì" / "Monday". */
export function formatWeekday(iso: string, locale: Locale): string {
  return dateTimeFormat(locale, "weekday").format(parseDate(iso));
}

/** Form-style date with the weekday: "lun 30/06/2025" / "Mon 30/06/2025". */
export function formatShortDay(iso: string, locale: Locale): string {
  return `${dateTimeFormat(locale, "weekdayShort").format(parseDate(iso))} ${formatDate(iso)}`;
}

/** The greeting of Today: weekday and date, e.g. { weekday: "Lunedì", date: "30/06/2025" }. */
export function formatGreetingDate(iso: string, locale: Locale): { weekday: string; date: string } {
  const weekday = formatWeekday(iso, locale);
  return { weekday: weekday.charAt(0).toUpperCase() + weekday.slice(1), date: formatDate(iso) };
}

// ---------------------------------------------------------------- working days
/** "today", "in 3 wd", "2 wd ago" — working days relative to as_of. */
export function relativeWd(wd: number, locale: Locale): string {
  if (wd === 0) return translate(locale, "rel.today");
  return wd > 0 ? translate(locale, "rel.in", { n: wd }) : translate(locale, "rel.ago", { n: -wd });
}

export function relativeTo(iso: string, asOf: string, locale: Locale): { wd: number; label: string } {
  const wd = workingDaysBetween(asOf, iso);
  return { wd, label: relativeWd(wd, locale) };
}

/** "+3 wd" / "−2 gg lav."; zero has no sign. */
export function signedWd(wd: number, locale: Locale): string {
  const unit = translate(locale, "unit.wd");
  if (wd === 0) return `0 ${unit}`;
  return `${wd > 0 ? "+" : "−"}${Math.abs(wd)} ${unit}`;
}
