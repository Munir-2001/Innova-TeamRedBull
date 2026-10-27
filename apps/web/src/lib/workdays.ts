/** Italian working days (weekends + national holidays), mirroring services/agent workdays.py. */

const DAY_MS = 86_400_000;

/** Parse YYYY-MM-DD as a UTC midnight Date (dates carry no time in business logic). */
export function parseDate(iso: string): Date {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

export function toIso(date: Date): string {
  return date.toISOString().slice(0, 10);
}

function easterSunday(year: number): Date {
  // Anonymous Gregorian algorithm.
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  return new Date(Date.UTC(year, month - 1, day));
}

const holidayCache = new Map<number, Set<string>>();

export function italianHolidays(year: number): Set<string> {
  const cached = holidayCache.get(year);
  if (cached) return cached;
  const fixed = ["01-01", "01-06", "04-25", "05-01", "06-02", "08-15", "11-01", "12-08", "12-25", "12-26"];
  const days = new Set(fixed.map((md) => `${year}-${md}`));
  days.add(toIso(new Date(easterSunday(year).getTime() + DAY_MS))); // Easter Monday
  holidayCache.set(year, days);
  return days;
}

export function isWorkingDay(date: Date): boolean {
  const weekday = date.getUTCDay();
  return weekday !== 0 && weekday !== 6 && !italianHolidays(date.getUTCFullYear()).has(toIso(date));
}

/** Working days in (from, to]; negative when `to` is before `from`. */
export function workingDaysBetween(fromIso: string, toIsoDate: string): number {
  const from = parseDate(fromIso);
  const to = parseDate(toIsoDate);
  if (from.getTime() === to.getTime()) return 0;
  const sign = to > from ? 1 : -1;
  const [lo, hi] = sign > 0 ? [from, to] : [to, from];
  let count = 0;
  for (let t = lo.getTime() + DAY_MS; t <= hi.getTime(); t += DAY_MS) {
    if (isWorkingDay(new Date(t))) count += 1;
  }
  return sign * count;
}
