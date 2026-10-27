import type { Metadata } from "next";

import { PageIntro } from "@/components/data/page-intro";
import { SuppliersTable } from "@/components/suppliers/suppliers-table";
import { api } from "@/lib/api/client";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export const metadata: Metadata = { title: "Suppliers" };

export default async function SuppliersPage() {
  await requireAccess("/suppliers");
  const { asOf } = await getAsOf();
  const { items } = await api.suppliers(asOf);
  const withRisk = items.filter((s) => s.at_risk > 0).length;
  const rated = items.filter((s) => s.late_rate !== null);
  const avgLate = rated.length ? Math.round((rated.reduce((a, s) => a + (s.late_rate ?? 0), 0) / rated.length) * 100) : null;
  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={`${withRisk} of ${items.length} suppliers have lines at risk.`}
        stats={[
          { label: "open lines", value: items.reduce((a, s) => a + s.open_lines, 0) },
          { label: "average late rate", value: avgLate === null ? "—" : `${avgLate}%` },
        ]}
      />
      <div className="flex justify-end">
        <a
          href={`/api/suppliers-csv?as_of=${asOf}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-2.5 text-sm font-medium shadow-xs transition-colors hover:bg-accent"
        >
          Download CSV
          <span className="text-xs text-muted-foreground">(supplier IDs only)</span>
        </a>
      </div>
      <SuppliersTable suppliers={items} />
    </div>
  );
}
