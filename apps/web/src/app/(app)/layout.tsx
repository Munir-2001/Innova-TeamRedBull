import { cookies } from "next/headers";

import { signOut } from "@/auth";
import { AppShell } from "@/components/shell/app-shell";
import { SIDEBAR_COOKIE } from "@/components/shell/sidebar";
import { getCounts, getMeta } from "@/lib/api/cached";
import { getT } from "@/lib/i18n/server";
import { navFor } from "@/lib/nav";
import { getAsOf } from "@/lib/request-context";
import { requireUser } from "@/lib/session";

export default async function AppLayout({ children }: LayoutProps<"/">) {
  const user = await requireUser();
  const { asOf, today } = await getAsOf();
  const [meta, badges, cookieStore, t] = await Promise.all([getMeta(), getCounts(asOf), cookies(), getT()]);

  async function signOutAction() {
    "use server";
    await signOut({ redirectTo: "/login" });
  }

  return (
    <AppShell
      nav={navFor(user.role, t)}
      counts={{ asOf, values: { followups: badges.followups, inbox: badges.inbox } }}
      user={{ name: user.name, role: user.role }}
      today={today}
      meta={{ dataStart: meta.data_start, dataEnd: meta.data_end, synthetic: meta.synthetic, realData: !meta.synthetic && meta.demo_real_data }}
      sidebarCollapsed={cookieStore.get(SIDEBAR_COOKIE)?.value === "collapsed"}
      signOutAction={signOutAction}
    >
      {children}
    </AppShell>
  );
}
