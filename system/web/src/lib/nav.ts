import type { T } from "@/lib/i18n/translate";
import { canAccess, type Role } from "@/lib/roles";

export type NavKey = "today" | "orders" | "customers" | "settings";
export type NavItem = { key: NavKey; href: string; label: string; shortcut?: string };

/** Sidebar order from docs/reference/ui-design-brief.md §3. Labels come from the dictionary (`nav.<key>`). */
export const NAV_ITEMS: readonly Omit<NavItem, "label">[] = [
  { key: "today", href: "/", shortcut: "G T" },
  { key: "orders", href: "/orders", shortcut: "G R" },
  { key: "customers", href: "/customers", shortcut: "G C" },
  { key: "settings", href: "/settings" },
];

/** The role's screens with their labels in the UI language (serialisable for the client shell). */
export function navFor(role: Role, t: T): NavItem[] {
  return NAV_ITEMS.filter((item) => canAccess(item.href, role)).map((item) => ({ ...item, label: t(`nav.${item.key}`) }));
}

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

const EXTRA_TITLES = [
  ["/forbidden", "title.forbidden"],
  ["/events", "title.event"],
] as const;

export function titleFor(pathname: string, t: T): string {
  const extra = EXTRA_TITLES.find(([prefix]) => isActive(pathname, prefix));
  if (extra) return t(extra[1]);
  const item = [...NAV_ITEMS].reverse().find((i) => isActive(pathname, i.href));
  if (!item) return "";
  if (item.key === "orders" && pathname !== "/orders") return t("title.poLine");
  return t(`nav.${item.key}`);
}
