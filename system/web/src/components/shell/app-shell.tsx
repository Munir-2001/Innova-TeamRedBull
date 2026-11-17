import { getT } from "@/lib/i18n/server";
import type { NavItem } from "@/lib/nav";
import type { ShellSim } from "@/lib/sim";

import { CommandPalette } from "./command-palette";
import { GlobalShortcuts } from "./global-shortcuts";
import { ReplayBanner } from "./replay-banner";
import { ShellProvider } from "./shell-context";
import { Sidebar } from "./sidebar";
import { TopBar } from "./top-bar";

export async function AppShell({
  nav,
  user,
  today,
  sim = null,
  meta,
  sidebarCollapsed,
  signOutAction,
  children,
}: {
  nav: readonly NavItem[];
  user: { name: string; role: string };
  today: string;
  /** simulation mode: "today" above is the simulated day */
  sim?: ShellSim | null;
  meta: { dataStart: string; dataEnd: string; synthetic: boolean; realData?: boolean };
  sidebarCollapsed: boolean;
  signOutAction: () => Promise<void>;
  children: React.ReactNode;
}) {
  const t = await getT();
  return (
    <ShellProvider today={today} sim={sim} {...meta}>
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-card focus:px-3 focus:py-2">
        {t("app.skip")}
      </a>
      <div className="flex min-h-dvh">
        <Sidebar
          items={nav}
          user={user}
          initialCollapsed={sidebarCollapsed}
          signOutAction={signOutAction}
        />
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar nav={nav} signOutAction={signOutAction} />
          <ReplayBanner />
          <main id="main" className="mx-auto w-full max-w-[1440px] min-w-0 flex-1 px-4 py-6 md:px-6 lg:px-8">
            {children}
          </main>
        </div>
      </div>
      <CommandPalette nav={nav} />
      <GlobalShortcuts />
    </ShellProvider>
  );
}
