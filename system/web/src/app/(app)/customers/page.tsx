import type { Metadata } from "next";

import { CustomerDeliveriesTable } from "@/components/customers/customer-deliveries-table";
import { EmptyState } from "@/components/data/empty-state";
import { PageIntro } from "@/components/data/page-intro";
import { api } from "@/lib/api/client";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { workingDaysBetween } from "@/lib/workdays";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return { title: t("customers.title") };
}

export default async function CustomerDeliveriesPage() {
  await requireAccess("/customers");
  const t = await getT();
  const { asOf } = await getAsOf();
  const { items, total } = await api.customerDeliveries(asOf);
  const dueSoon = items.filter((c) => c.due !== null && workingDaysBetween(asOf, c.due) <= 5).length;
  const late = items.filter((c) => c.worst_state === "overdue" || c.worst_state === "confirmed_late").length;
  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={t.n("customers.sentence", total)}
        stats={[
          { label: t("customers.dueSoon"), value: dueSoon, tone: dueSoon ? "risk" : undefined },
          { label: t("customers.waitingLate"), value: late, tone: late ? "late" : undefined },
        ]}
      />
      {items.length ? (
        <CustomerDeliveriesTable items={items} asOf={asOf} />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs">
          <EmptyState title={t("customers.empty")} />
        </div>
      )}
    </div>
  );
}
