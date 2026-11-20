const ISO = /^\d{4}-\d{2}-\d{2}$/;
export const AS_OF_PARAM = "as_of";

/** Today in Italy, as YYYY-MM-DD. */
export function todayInRome(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Rome",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

export function isRealDate(value: string): boolean {
  if (!ISO.test(value)) return false;
  const d = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().startsWith(value);
}

/** Validated as_of: a real date not after today; anything else falls back to today. */
export function resolveAsOf(raw: unknown, today: string): string {
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string" || !isRealDate(value) || value > today) return today;
  return value;
}

export function isReplay(asOf: string, today: string): boolean {
  return asOf !== today;
}

/** Add (or drop, when it is today) the as_of param to an internal href. */
export function withAsOf(href: string, asOf: string, today: string): string {
  const [path, query = ""] = href.split("?");
  const params = new URLSearchParams(query);
  if (isReplay(asOf, today)) params.set(AS_OF_PARAM, asOf);
  else params.delete(AS_OF_PARAM);
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}
