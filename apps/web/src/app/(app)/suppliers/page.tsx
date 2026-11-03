import type { Metadata } from "next";

import { PageIntro } from "@/components/data/page-intro";
import { SuppliersTable } from "@/components/suppliers/suppliers-table";
import { api } from "@/lib/api/client";
import { formatNumber, formatPercent } from "@/lib/format";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return { title: t("suppliers.title") };
}

export default async function SuppliersPage() {
  await requireAccess("/suppliers");
  const t = await getT();
  const { asOf } = await getAsOf();
  const { items } = await api.suppliers(asOf);
  const withRisk = items.filter((s) => s.at_risk > 0).length;
  const rated = items.filter((s) => s.late_rate !== null);
  const avgLate = rated.length ? rated.reduce((a, s) => a + (s.late_rate ?? 0), 0) / rated.length : null;
  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={t("suppliers.sentence", { withRisk, total: items.length })}
        stats={[
          { label: t("suppliers.openLines"), value: formatNumber(items.reduce((a, s) => a + s.open_lines, 0), t.locale) },
          { label: t("suppliers.avgLateRate"), value: avgLate === null ? "—" : formatPercent(avgLate, t.locale) },
        ]}
      />
      <div className="flex justify-end">
        <a
          href={`/api/suppliers-csv?as_of=${asOf}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-2.5 text-sm font-medium shadow-xs transition-colors hover:bg-accent"
        >
          {t("suppliers.downloadCsv")}
          <span className="text-xs text-muted-foreground">{t("suppliers.idsOnly")}</span>
        </a>
      </div>
      <SuppliersTable suppliers={items} />
    </div>
  );
}
