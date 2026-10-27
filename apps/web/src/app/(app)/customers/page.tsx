import type { Metadata } from "next";

import { CustomerDeliveriesTable } from "@/components/customers/customer-deliveries-table";
import { EmptyState } from "@/components/data/empty-state";
import { PageIntro } from "@/components/data/page-intro";
import { api } from "@/lib/api/client";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { workingDaysBetween } from "@/lib/workdays";

export const metadata: Metadata = { title: "Customer deliveries" };

export default async function CustomerDeliveriesPage() {
  await requireAccess("/customers");
  const { asOf } = await getAsOf();
  const { items, total } = await api.customerDeliveries(asOf);
  const dueSoon = items.filter((c) => c.due !== null && workingDaysBetween(asOf, c.due) <= 5).length;
  const late = items.filter((c) => c.worst_state === "overdue" || c.worst_state === "confirmed_late").length;
  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={`${total} customer ${total === 1 ? "delivery depends" : "deliveries depend"} on PO lines at risk.`}
        stats={[
          { label: "due in the next 5 wd", value: dueSoon, tone: dueSoon ? "risk" : undefined },
          { label: "waiting on a late or overdue line", value: late, tone: late ? "late" : undefined },
        ]}
      />
      {items.length ? (
        <CustomerDeliveriesTable items={items} asOf={asOf} />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs">
          <EmptyState title="No customer delivery depends on a PO line at risk" />
        </div>
      )}
    </div>
  );
}
