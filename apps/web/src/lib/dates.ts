import { parseDate, workingDaysBetween } from "@/lib/workdays";

const SHORT = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
const LONG = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const WEEKDAY = new Intl.DateTimeFormat("en-GB", { weekday: "long", timeZone: "UTC" });
const DAY_MONTH = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", timeZone: "UTC" });
const TIME = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Rome" });

/** "12 Mar", or "12 Mar 2024" when the year differs from the reference year. */
export function formatDay(iso: string, referenceIso?: string): string {
  const date = parseDate(iso);
  if (referenceIso && parseDate(referenceIso).getUTCFullYear() !== date.getUTCFullYear()) {
    return LONG.format(date);
  }
  return SHORT.format(date);
}

export function formatLongDay(iso: string): string {
  return LONG.format(parseDate(iso));
}

const WEEKDAY_SHORT = new Intl.DateTimeFormat("en-GB", { weekday: "short", timeZone: "UTC" });

/** Form-style date as typed on Italian documents: "Mon 30.06.2025". */
export function formatShortDay(iso: string): string {
  const [year, month, day] = iso.split("-");
  return `${WEEKDAY_SHORT.format(parseDate(iso))} ${day}.${month}.${year}`;
}

export function formatGreetingDate(iso: string): { weekday: string; date: string } {
  const date = parseDate(iso);
  return { weekday: WEEKDAY.format(date), date: DAY_MONTH.format(date) };
}

export function formatTime(isoDateTime: string): string {
  return TIME.format(new Date(isoDateTime));
}

/** "today", "in 3 wd", "2 wd ago" — working days relative to as_of. */
export function relativeWd(wd: number): string {
  if (wd === 0) return "today";
  return wd > 0 ? `in ${wd} wd` : `${-wd} wd ago`;
}

export function relativeTo(iso: string, asOf: string): { wd: number; label: string } {
  const wd = workingDaysBetween(asOf, iso);
  return { wd, label: relativeWd(wd) };
}

export function signedWd(wd: number): string {
  if (wd === 0) return "0 wd";
  return `${wd > 0 ? "+" : "−"}${Math.abs(wd)} wd`;
}
