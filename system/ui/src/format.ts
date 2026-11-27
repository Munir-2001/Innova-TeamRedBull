import type { Lang } from "./api/engine";

const INTL: Record<Lang, string> = { it: "it-IT", en: "en-GB" };

/** A day as the locale writes it. Dates are dates: no time, no time zone shift. */
export function fmtDay(iso: string | null | undefined, lang: Lang): string {
  if (!iso) return "—";
  const date = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(INTL[lang], { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" }).format(date);
}

/** A moment as the locale writes it, day and time, in Italian time (the plant's clock). */
export function fmtDayTime(iso: string | null | undefined, lang: Lang): { day: string; time: string } {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) return { day: "—", time: "—" };
  const zone = { timeZone: "Europe/Rome" } as const;
  return {
    day: new Intl.DateTimeFormat(INTL[lang], { day: "2-digit", month: "2-digit", year: "numeric", ...zone }).format(date),
    time: new Intl.DateTimeFormat(INTL[lang], { hour: "2-digit", minute: "2-digit", hour12: false, ...zone }).format(date),
  };
}

export function fmtNum(value: number | null | undefined, lang: Lang, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat(INTL[lang], { maximumFractionDigits: digits }).format(value);
}

export function fmtPct(share: number | null | undefined, lang: Lang): string {
  if (share === null || share === undefined) return "—";
  return `${fmtNum(share * 100, lang)}%`;
}

/** The item's description from the item reference (absent: none, the code stands alone). */
export function describe(code: string | null | undefined, descriptions: Record<string, string> | undefined): string | null {
  return code ? (descriptions?.[code] ?? null) : null;
}

/** `{name}` placeholders of a dictionary text. */
export function fill(text: string, vars: Record<string, string | number>): string {
  return text.replace(/\{(\w+)\}/g, (_, name: string) => String(vars[name] ?? ""));
}
