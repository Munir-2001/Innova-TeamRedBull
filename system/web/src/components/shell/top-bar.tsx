"use client";

import { SearchIcon } from "lucide-react";
import { usePathname } from "next/navigation";

import { useT } from "@/lib/i18n/client";
import { titleFor, type NavItem } from "@/lib/nav";

import { AsOfPicker } from "./as-of-picker";
import { LanguageToggle } from "./language-toggle";
import { MobileNav } from "./mobile-nav";
import { useShell } from "./shell-context";
import { SimClock } from "./sim-clock";

export function TopBar({ nav, signOutAction }: { nav: readonly NavItem[]; signOutAction: () => Promise<void> }) {
  const t = useT();
  const pathname = usePathname();
  const { setPaletteOpen, synthetic, realData, sim, asOf } = useShell();
  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b sm:gap-3 bg-background/80 px-4 backdrop-blur-md supports-[backdrop-filter]:bg-background/70 md:px-6">
      <MobileNav items={nav} signOutAction={signOutAction} />
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        <h1 className="truncate text-base font-semibold tracking-tight">{titleFor(pathname, t)}</h1>
        {sim ? (
          <span
            className="inline-flex h-5 items-center rounded-full border border-replay-foreground/30 bg-replay px-2 text-[0.6875rem] font-medium text-replay-foreground max-md:hidden"
            title={t("sim.badgeTitle")}
            data-testid="sim-badge"
          >
            {t("sim.badge")}
          </span>
        ) : null}
        {synthetic ? (
          <span
            className="inline-flex h-5 items-center rounded-full border px-2 text-[0.6875rem] font-medium text-muted-foreground max-md:hidden"
            title={t("top.syntheticTitle")}
          >
            {t("top.synthetic")}
          </span>
        ) : realData ? (
          <span
            className="inline-flex h-5 items-center rounded-full border px-2 text-[0.6875rem] font-medium text-muted-foreground max-md:hidden"
            title={t("top.realTitle")}
            data-testid="real-data-badge"
          >
            {t("top.real")}
          </span>
        ) : null}
      </div>
      <button
        type="button"
        onClick={() => setPaletteOpen(true)}
        aria-keyshortcuts="Meta+K Control+K"
        className="inline-flex h-8 w-64 items-center gap-2 rounded-md border bg-muted/40 px-2.5 text-sm text-muted-foreground shadow-xs transition-colors hover:bg-muted max-lg:w-48 max-md:w-8 max-md:justify-center max-md:px-0"
      >
        <SearchIcon className="size-4 shrink-0" strokeWidth={1.75} aria-hidden />
        <span className="flex-1 text-left max-md:sr-only">{t("top.search")}</span>
        <kbd aria-hidden className="pointer-events-none hidden h-5 items-center gap-0.5 rounded border bg-background px-1.5 font-mono text-[0.6875rem] font-medium md:inline-flex">
          ⌘K
        </kbd>
      </button>
      <LanguageToggle />
      {sim?.canMove ? <SimClock sim={sim} asOf={asOf} /> : null}
      <AsOfPicker />
    </header>
  );
}
