import { canAccess, type Role } from "@/lib/roles";

export type AccessDecision = "allow" | "login" | "home" | "forbidden" | "unauthorized";

const PUBLIC_PREFIXES = ["/login", "/api/auth", "/session-ended"] as const;

function hasPrefix(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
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

/** Only same-origin relative paths are accepted as post-login redirect targets. */
export function safeRedirectPath(value: unknown, fallback = "/"): string {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) {
    return fallback;
  }
  if (value.includes("\\") || CONTROL_CHARS.test(value) || hasPrefix(value.split("?")[0], "/login")) {
    return fallback;
  }
  return value;
}
