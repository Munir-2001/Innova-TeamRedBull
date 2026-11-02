export const ROLES = ["planner", "controller", "admin"] as const;
export type Role = (typeof ROLES)[number];

export function isRole(value: unknown): value is Role {
  return typeof value === "string" && (ROLES as readonly string[]).includes(value);
}

const ALL: readonly Role[] = ROLES;

/**
 * Every app route and the roles allowed on it. Deny by default: a route missing here is
 * forbidden for everyone, so a new screen cannot ship without a deliberate role decision.
 * A key matches itself and its sub-paths ("/" matches only itself).
 */
export const ROUTE_ROLES: Readonly<Record<string, readonly Role[]>> = {
  "/": ALL,
  "/orders": ALL,
  "/events": ALL, // delay event detail, opened from Today
  "/followups": ALL,
  "/inbox": ALL,
  "/suppliers": ALL,
  "/customers": ALL,
  "/forbidden": ALL,
  "/dev": ALL, // component gallery; hidden in production builds unless ENABLE_DEV_UI=1
  "/settings": ["admin"],
};

function matches(pathname: string, route: string): boolean {
  return route === "/" ? pathname === "/" : pathname === route || pathname.startsWith(`${route}/`);
}

export function canAccess(pathname: string, role: Role): boolean {
  const route = Object.keys(ROUTE_ROLES).find((r) => matches(pathname, r));
  return route !== undefined && ROUTE_ROLES[route].includes(role);
}
