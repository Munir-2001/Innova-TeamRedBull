import { canAccess, type Role } from "@/lib/roles";

export type NavKey = "today" | "orders" | "customers" | "followups" | "inbox" | "suppliers" | "settings";
export type NavItem = { key: NavKey; href: string; label: string; shortcut?: string };

/** Sidebar order from docs/ui-design-brief.md §3. */
export const NAV_ITEMS: readonly NavItem[] = [
  { key: "today", href: "/", label: "Today", shortcut: "G T" },
  { key: "orders", href: "/orders", label: "Orders at risk", shortcut: "G R" },
  { key: "customers", href: "/customers", label: "Customer deliveries", shortcut: "G C" },
  { key: "followups", href: "/followups", label: "Follow-ups", shortcut: "G F" },
  { key: "inbox", href: "/inbox", label: "Inbox", shortcut: "G I" },
  { key: "suppliers", href: "/suppliers", label: "Suppliers", shortcut: "G S" },
  { key: "settings", href: "/settings", label: "Settings" },
];

export function navFor(role: Role): NavItem[] {
  return NAV_ITEMS.filter((item) => canAccess(item.href, role));
}

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

const EXTRA_TITLES: ReadonlyArray<readonly [string, string]> = [
  ["/dev/ui", "Components"],
  ["/forbidden", "No access"],
  ["/events", "Delay event"],
];

export function titleFor(pathname: string): string {
  const extra = EXTRA_TITLES.find(([prefix]) => isActive(pathname, prefix));
  if (extra) return extra[1];
  const item = [...NAV_ITEMS].reverse().find((i) => isActive(pathname, i.href));
  if (!item) return "";
  if (item.key === "orders" && pathname !== "/orders") return "PO line";
  if (item.key === "suppliers" && pathname !== "/suppliers") return "Supplier";
  return item.label;
}
