import { canAccess, type Role } from "@/lib/roles";

export type AccessDecision = "allow" | "login" | "home" | "forbidden" | "unauthorized";

const PUBLIC_PREFIXES = ["/login", "/api/auth", "/session-ended"] as const;

function hasPrefix(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/** The day and mode of a retired screen's link, kept in the /ui hash route. */
function hashQuery(search: URLSearchParams): string {
  const params = new URLSearchParams();
  const asOf = search.get("as_of");
  if (asOf && /^\d{4}-\d{2}-\d{2}$/.test(asOf)) params.set("as_of", asOf);
  if (search.get("mode") === "with_slip") params.set("mode", "with_slip");
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

const EVENT_PATH = /^\/events\/((?:announced|predicted)-\d{1,12})\/?$/;

/**
 * The retired system/web screens (20 Nov 2026: system/ui at /ui is the only frontend) and their
 * /ui equivalents, so old links and bookmarks still land on the same screen. Null for any other
 * path. The simulation page is the band on every /ui screen.
 */
export function retiredTarget(pathname: string, search: URLSearchParams): string | null {
  const q = hashQuery(search);
  if (pathname === "/") return `/ui#/${q}`;
  const event = EVENT_PATH.exec(pathname);
  if (event) return `/ui#/events/${event[1]}${q}`;
  if (hasPrefix(pathname, "/events")) return `/ui#/${q}`;
  if (hasPrefix(pathname, "/orders")) return `/ui#/orders${q}`;
  if (hasPrefix(pathname, "/customers")) return `/ui#/customers${q}`;
  if (hasPrefix(pathname, "/simulation")) return `/ui#/${q}`;
  if (hasPrefix(pathname, "/settings")) return "/ui#/settings";
  return null;
}

/** Route guard used by the proxy. Pure, so it is unit-tested without a server. */
export function decideAccess(pathname: string, role: Role | null): AccessDecision {
  if (PUBLIC_PREFIXES.some((p) => hasPrefix(pathname, p))) {
    return role && pathname === "/login" ? "home" : "allow";
  }
  if (!role) return hasPrefix(pathname, "/api") ? "unauthorized" : "login";
  if (hasPrefix(pathname, "/api")) return "allow"; // route handlers check roles themselves
  return canAccess(pathname, role) ? "allow" : "forbidden";
}

const CONTROL_CHARS = /[\u0000-\u001f\u007f]/;

/** Where a signed-in user lands: the system/ui app. */
export const HOME = "/ui";

/** Only same-origin relative paths are accepted as post-login redirect targets. */
export function safeRedirectPath(value: unknown, fallback = HOME): string {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) {
    return fallback;
  }
  if (value.includes("\\") || CONTROL_CHARS.test(value) || hasPrefix(value.split("?")[0], "/login")) {
    return fallback;
  }
  return value;
}
