"use client";

import {
  CalendarCheckIcon,
  FlaskConicalIcon,
  LogOutIcon,
  PanelLeftCloseIcon,
  PanelLeftOpenIcon,
  SettingsIcon,
  TriangleAlertIcon,
  TruckIcon,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useT } from "@/lib/i18n/client";
import { hasMessage } from "@/lib/i18n/translate";
import { isActive, type NavItem, type NavKey } from "@/lib/nav";
import { cn } from "@/lib/utils";

import { ThemeToggle } from "./theme-toggle";
import { useAsOfHref } from "./use-as-of-href";

export const NAV_ICONS: Record<NavKey, LucideIcon> = {
  today: CalendarCheckIcon,
  orders: TriangleAlertIcon,
  customers: TruckIcon,
  simulation: FlaskConicalIcon,
  settings: SettingsIcon,
};

export const SIDEBAR_COOKIE = "innova_sidebar";

export function Sidebar({
  items,
  user,
  initialCollapsed,
  signOutAction,
}: {
  items: readonly NavItem[];
  user: { name: string; role: string };
  initialCollapsed: boolean;
  signOutAction: () => Promise<void>;
}) {
  const t = useT();
  const pathname = usePathname();
  const href = useAsOfHref();
  const [collapsed, setCollapsed] = useState(initialCollapsed);

  function toggle() {
    const next = !collapsed;
    setCollapsed(next);
    document.cookie = `${SIDEBAR_COOKIE}=${next ? "collapsed" : "open"}; path=/; max-age=31536000; samesite=lax`;
  }

  const roleKey = `role.${user.role}`;
  const initials = user.name
    .split(/\s+/)
    .filter((part) => /^\p{L}/u.test(part)) // skip "(admin)" and similar
    .map((part) => part[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();

  return (
    <aside
      data-collapsed={collapsed}
      className={cn(
        "sticky top-0 z-40 flex h-dvh shrink-0 flex-col max-md:hidden border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[width] duration-200 ease-out",
        collapsed ? "w-[3.25rem]" : "w-60 max-md:w-[3.25rem]",
      )}
    >
      <div className={cn("flex h-14 shrink-0 items-center gap-2.5 px-3", collapsed && "justify-center px-0", "max-md:justify-center max-md:px-0")}>
        <span
          aria-hidden
          className="flex size-7 shrink-0 items-center justify-center rounded-md bg-primary text-[0.8125rem] font-semibold text-primary-foreground"
        >
          I
        </span>
        <span className={cn("flex min-w-0 flex-col leading-tight max-md:sr-only", collapsed && "sr-only")}>
          <span className="truncate text-sm font-semibold">Innova</span>
          <span className="truncate text-xs text-muted-foreground">{t("app.name")}</span>
        </span>
      </div>

      <nav aria-label={t("nav.main")} className={cn("flex flex-1 flex-col gap-0.5 px-2 pt-2", collapsed && "items-center")}>
        <span className={cn("px-2 pb-1 text-xs font-medium text-muted-foreground max-md:hidden", collapsed && "hidden")}>
          {t("nav.section")}
        </span>
        {items.map((item) => {
          const Icon = NAV_ICONS[item.key];
          const active = isActive(pathname, item.href);
          const link = (
            <Link
              key={item.key}
              href={href(item.href)}
              aria-current={active ? "page" : undefined}
              title={item.label}
              className={cn(
                "group/nav flex h-8 items-center gap-2 rounded-md px-2 text-sm transition-colors duration-150 max-md:size-8 max-md:justify-center max-md:px-0",
                active
                  ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
                  : "text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
                collapsed && "size-8 justify-center px-0",
              )}
            >
              <Icon className="size-4 shrink-0 transition-transform duration-200 ease-out group-hover/nav:scale-110" strokeWidth={1.75} aria-hidden />
              {collapsed ? (
                <span className="sr-only">{item.label}</span>
              ) : (
                <span className="flex-1 truncate max-md:sr-only">{item.label}</span>
              )}
            </Link>
          );
          return collapsed ? (
            <Tooltip key={item.key}>
              <TooltipTrigger render={link} />
              <TooltipContent side="right">{item.label}</TooltipContent>
            </Tooltip>
          ) : (
            link
          );
        })}
      </nav>

      <div className={cn("flex flex-col gap-2 p-2", collapsed && "items-center", "max-md:items-center")}>
        <div className={cn("flex items-center justify-between gap-1 px-1 max-md:flex-col", collapsed && "flex-col")}>
          <ThemeToggle compact={collapsed} />
          <button
            type="button"
            onClick={toggle}
            aria-label={collapsed ? t("nav.expand") : t("nav.collapse")}
            title={collapsed ? t("nav.expand") : t("nav.collapse")}
            className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-sidebar-foreground max-md:hidden"
          >
            {collapsed ? <PanelLeftOpenIcon className="size-4" strokeWidth={1.75} /> : <PanelLeftCloseIcon className="size-4" strokeWidth={1.75} />}
          </button>
        </div>
        <div
          className={cn(
            "flex items-center gap-2.5 rounded-lg p-1.5 transition-colors hover:bg-sidebar-accent max-md:flex-col max-md:justify-center",
            collapsed && "flex-col justify-center",
          )}
        >
          <span
            aria-hidden
            className="flex size-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-neutral-200 to-neutral-300 text-xs font-semibold text-neutral-700 dark:from-neutral-700 dark:to-neutral-800 dark:text-neutral-200"
          >
            {initials}
          </span>
          <div className={cn("flex min-w-0 flex-1 flex-col leading-tight max-md:hidden", collapsed && "hidden")}>
            <span className="truncate text-sm font-medium" data-testid="current-user">
              {user.name}
            </span>
            <span className="truncate text-xs text-muted-foreground capitalize" data-testid="current-role">
              {hasMessage(roleKey) ? t(roleKey) : user.role}
            </span>
          </div>
          <form action={signOutAction}>
            <button
              type="submit"
              aria-label={t("nav.signOut")}
              title={t("nav.signOut")}
              className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-background hover:text-foreground"
            >
              <LogOutIcon className="size-4" strokeWidth={1.75} />
            </button>
          </form>
        </div>
      </div>
    </aside>
  );
}
