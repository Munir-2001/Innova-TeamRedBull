import type { Metadata } from "next";
import Link from "next/link";

import { Panel } from "@/components/data/panel";
import { AssignmentsTable } from "@/components/settings/assignments-table";
import { api } from "@/lib/api/client";
import { getT } from "@/lib/i18n/server";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("assign.title") };
}

/** Admin: which suppliers (or buyer codes) each buyer sees when planner scoping is on. */
export default async function AssignmentsPage() {
  await requireAccess("/settings/assignments");
  const t = await getT();
  const data = await api.assignments();
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4">
      <Link href="/settings" className="w-fit text-sm text-muted-foreground hover:text-foreground">
        ← {t("settings.title")}
      </Link>
      <Panel title={t("assign.title")}>
        <div className="flex flex-col gap-1 border-b px-4 py-3 text-sm">
          <p>{t("assign.intro")}</p>
          <p className="text-muted-foreground" data-testid="scoping-state">
            {data.scoping ? t("assign.scopingOn") : t("assign.scopingOff")}
          </p>
        </div>
        <AssignmentsTable users={data.users} supplierAccounts={data.supplier_accounts} buyerCodes={data.buyer_codes} />
      </Panel>
    </div>
  );
}
