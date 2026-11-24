/**
 * Hash routes without a router dependency: `#/` (Supplier follow-up), `#/events/<key>` (the same
 * page with that case open), `#/orders`, `#/suppliers`, `#/suppliers/<account>`, `#/customers`,
 * `#/confirmations`, `#/settings`, each with `?as_of=&mode=`.
 */
import type { Mode } from "./api/engine";

export type Page = "today" | "orders" | "event" | "suppliers" | "confirmations" | "customers" | "settings";

const PATHS: Partial<Record<Page, string>> = { orders: "/orders", suppliers: "/suppliers", confirmations: "/confirmations", customers: "/customers", settings: "/settings" };
export type Route = { page: Page; key?: string; asOf?: string; mode: Mode };

const ISO = /^\d{4}-\d{2}-\d{2}$/;

/** `announced-<n>` / `predicted-<n>`, as the web's `isEventKey`. */
export function isEventKey(key: string): boolean {
  return /^(announced|predicted)-\d{1,12}$/.test(key);
}

/** A supplier account as the route carries it (letters, digits, `-`, `_`). */
export function isSupplierId(id: string): boolean {
  return /^[A-Za-z0-9_-]{1,40}$/.test(id);
}

export function isDay(value: string | null | undefined): value is string {
  if (!value || !ISO.test(value)) return false;
  const d = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().startsWith(value);
}

/** Anything unknown is Today; a malformed day or mode is dropped (the server's default day applies). */
export function parseRoute(hash: string): Route {
  const [path = "", query = ""] = hash.replace(/^#/, "").split("?");
  const params = new URLSearchParams(query);
  const day = params.get("as_of");
  const base = { asOf: isDay(day) ? day : undefined, mode: (params.get("mode") === "with_slip" ? "with_slip" : "announced") as Mode };
  const page = (Object.keys(PATHS) as Page[]).find((p) => PATHS[p] === path);
  if (page) return { page, ...base };
  const event = /^\/events\/([^/]+)$/.exec(path);
  if (event && isEventKey(event[1])) return { page: "event", key: event[1], ...base };
  const supplier = /^\/suppliers\/([^/]+)$/.exec(path);
  if (supplier && isSupplierId(supplier[1])) return { page: "suppliers", key: supplier[1], ...base };
  return { page: "today", ...base };
}

export function formatRoute(route: Route): string {
  const path =
    route.page === "event" && route.key
      ? `/events/${route.key}`
      : route.page === "suppliers" && route.key
        ? `/suppliers/${route.key}`
        : (PATHS[route.page] ?? "/");
  const params = new URLSearchParams();
  if (route.asOf) params.set("as_of", route.asOf);
  if (route.mode !== "announced") params.set("mode", route.mode);
  const qs = params.toString();
  return `#${path}${qs ? `?${qs}` : ""}`;
}
