/**
 * Role names of both role models (agent setting ROLE_MODEL): legacy planner / controller / admin,
 * v2 buyer / mrp_controller / sales / admin. The agent sends the signed-in user's role in the
 * running model and its capabilities (the permission table lives in the agent,
 * `innova_agent/roles.py`); actions check capabilities, routes check roles (below).
 */
export const ROLES = ["planner", "controller", "admin", "buyer", "mrp_controller", "sales"] as const;
export type Role = (typeof ROLES)[number];

export const CAPABILITIES = ["act_on_events", "approve_drafts", "reset_demo", "export", "manage_users", "view_customers"] as const;
export type Capability = (typeof CAPABILITIES)[number];

export function isRole(value: unknown): value is Role {
  return typeof value === "string" && (ROLES as readonly string[]).includes(value);
}

/** Does this user (its capabilities from the agent) have the capability? */
export function can(user: { capabilities: readonly string[] }, capability: Capability): boolean {
  return user.capabilities.includes(capability);
}

const ALL: readonly Role[] = ROLES;

/**
 * Every app route and the roles allowed on it. Deny by default: a route missing here is
 * forbidden for everyone. The screens inside /ui are decided per role by `screensFor`
 * (`lib/ui-api.ts`) and enforced on every `/api/ui/*` data route.
 * A key matches itself and its sub-paths ("/" matches only itself).
 */
export const ROUTE_ROLES: Readonly<Record<string, readonly Role[]>> = {
  "/ui": ALL, // the system/ui app (public/ui), the only frontend: its HTML, scripts and styles need a session
  "/forbidden": ALL,
};

function matches(pathname: string, route: string): boolean {
  return route === "/" ? pathname === "/" : pathname === route || pathname.startsWith(`${route}/`);
}

export function canAccess(pathname: string, role: Role): boolean {
  const route = Object.keys(ROUTE_ROLES).find((r) => matches(pathname, r));
  return route !== undefined && ROUTE_ROLES[route].includes(role);
}
