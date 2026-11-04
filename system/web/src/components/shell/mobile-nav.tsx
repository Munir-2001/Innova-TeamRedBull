"use client";

import { LogOutIcon, MenuIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { useT } from "@/lib/i18n/client";
import { isActive, type NavItem } from "@/lib/nav";
import { cn } from "@/lib/utils";

import { NAV_ICONS } from "./sidebar";
import { ThemeToggle } from "./theme-toggle";
import { useAsOfHref } from "./use-as-of-href";

/**
 * Below md the sidebar rail is gone (it took a seventh of a phone's width): the navigation opens
 * in a sheet from the menu button of the top bar instead.
 */
export function MobileNav({ items, signOutAction }: { items: readonly NavItem[]; signOutAction: () => Promise<void> }) {
  const t = useT();
  const pathname = usePathname();
  const href = useAsOfHref();
  const [open, setOpen] = useState(false);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger
        aria-label={t("nav.menu")}
        className="-ml-1 flex size-9 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground md:hidden"
      >
        <MenuIcon className="size-5" strokeWidth={1.75} aria-hidden />
      </SheetTrigger>
      <SheetContent side="left" className="w-72 gap-0 p-0">
        <SheetHeader className="border-b">
          <SheetTitle>Innova</SheetTitle>
        </SheetHeader>
        <nav aria-label={t("nav.mobile")} className="flex flex-1 flex-col gap-0.5 p-2">
          {items.map((item) => {
            const Icon = NAV_ICONS[item.key];
            const active = isActive(pathname, item.href);
            return (
              <Link
                key={item.key}
                href={href(item.href)}
                aria-current={active ? "page" : undefined}
                onClick={() => setOpen(false)}
                className={cn(
                  "flex h-10 items-center gap-2.5 rounded-md px-3 text-sm transition-colors",
                  active ? "bg-accent font-medium text-accent-foreground" : "text-foreground/80 hover:bg-accent hover:text-accent-foreground",
                )}
              >
                <Icon className="size-4 shrink-0" strokeWidth={1.75} aria-hidden />
                {item.label}
              </Link>
            );
          })}
        </nav>
        <div className="flex items-center justify-between gap-2 border-t p-3">
          <ThemeToggle compact={false} />
          <form action={signOutAction}>
            <button
              type="submit"
              className="inline-flex h-9 items-center gap-1.5 rounded-md px-3 text-sm text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <LogOutIcon className="size-4" strokeWidth={1.75} aria-hidden /> {t("nav.signOut")}
            </button>
          </form>
        </div>
      </SheetContent>
    </Sheet>
  );
}
