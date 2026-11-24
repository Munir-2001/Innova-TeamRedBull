import type { Bi, Lang, Text } from "../api/types";

/** Picks the right language from a bilingual value. A plain string (e.g. from a live backend) is shown as is. */
export const tx = (t: Text | null | undefined, lang: Lang): string =>
  t == null ? "" : typeof t === "string" ? t : (t[lang] ?? t.en);

export const bi = (en: string, it: string): Bi => ({ en, it });

const locale = (lang: Lang) => (lang === "en" ? "en-GB" : "it-IT");

/** "17 Nov 2026" / "17 nov 2026". Accepts yyyy-mm-dd or a full ISO timestamp. */
export const fmtDay = (iso: string | null | undefined, lang: Lang, opts?: Intl.DateTimeFormatOptions) => {
  if (!iso) return "—";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(locale(lang), {
    ...(opts ?? { day: "2-digit", month: "short", year: "numeric" }),
    ...(iso.length === 10 ? { timeZone: "UTC" } : {}),
  });
};

/** "Tue 17 Nov 2026, 08:47" / "mar 17 nov 2026, 08:47". */
export const fmtDateTime = (iso: string | null | undefined, lang: Lang) => {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(locale(lang), {
    weekday: "short",
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
};

/** dd/mm for compact tables. */
export const dm = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;

export const LANG_NAME: Record<Lang, Bi> = {
  en: { en: "English", it: "inglese" },
  it: { en: "Italian", it: "italiano" },
};
