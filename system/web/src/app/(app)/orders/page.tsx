import type { Metadata } from "next";

import { LineSheet } from "@/components/line-detail/line-sheet";
import { LinesTable } from "@/components/lines/lines-table";
import { PageIntro } from "@/components/data/page-intro";
import { FilterChips, type ChipDef } from "@/components/table/filter-chips";
import { api } from "@/lib/api/client";
import { STATES } from "@/lib/api/schemas";
import { parseLineFilters, supplierOptions } from "@/lib/filters";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { stateLabel } from "@/lib/state";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("orders.title") };
}

export default async function OrdersPage({ searchParams }: PageProps<"/orders">) {
  await requireAccess("/orders");
  const raw = await searchParams;
  const { asOf } = await getAsOf();
  const filters = parseLineFilters(raw);
  const t = await getT();
  // Supplier / group options come from the same lines without the supplier and group filters,
  // so picking one supplier does not hide the others from the chip.
  const bySupplier = filters.supplier.length > 0 || filters.group !== undefined;
  const [page, unfiltered, planners] = await Promise.all([
    api.lines(asOf, filters),
    bySupplier ? api.lines(asOf, { ...filters, supplier: [], group: undefined }) : null,
    api.planners(),
  ]);

  const lines = page.items;
  const overdue = lines.filter((l) => l.state === "overdue").length;
  const late = lines.filter((l) => l.state === "confirmed_late").length;
  const highRisk = lines.filter((l) => (l.risk.score ?? 0) >= 70).length;
  const { suppliers, groups } = supplierOptions((unfiltered ?? page).items, filters.supplier);

  const chips: ChipDef[] = [
    {
      kind: "segmented",
      param: "scope",
      label: t("orders.scope"),
      defaultValue: "at_risk",
      options: [
        { value: "at_risk", label: t("orders.scopeAtRisk") },
        { value: "open", label: t("orders.scopeOpen") },
      ],
    },
    {
      kind: "segmented",
      param: "horizon",
      label: t("orders.horizon"),
      defaultValue: "10",
      options: [
        { value: "5", label: t("orders.horizonWd", { n: 5 }) },
        { value: "10", label: t("orders.horizonWd", { n: 10 }) },
        { value: "20", label: t("orders.horizonWd", { n: 20 }) },
      ],
    },
    {
      kind: "multi",
      param: "supplier",
      label: t("orders.supplier"),
      options: suppliers,
    },
    { kind: "single", param: "group", label: t("orders.group"), options: groups.map((g) => ({ value: g, label: g })) },
    // Hidden until planner_assignment has rows (the ERP export has no planner field).
    ...(planners.items.length
      ? [
          {
            kind: "single",
            param: "planner",
            label: t("orders.planner"),
            options: planners.items.map((p) => ({ value: String(p.id), label: p.name })),
          } satisfies ChipDef,
        ]
      : []),
    {
      kind: "multi",
      param: "state",
      label: t("orders.state"),
      options: STATES.filter((s) => s !== "received" && s !== "cancelled").map((s) => ({ value: s, label: stateLabel(s, t) })),
    },
    {
      kind: "single",
      param: "risk",
      label: t("orders.riskMin"),
      options: [
        { value: "40", label: "40" },
        { value: "60", label: "60" },
        { value: "80", label: "80" },
      ],
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={
          filters.scope === "at_risk"
            ? t("orders.sentenceAtRisk", { n: page.total, h: filters.horizon_wd })
            : t("orders.sentenceOpen", { n: page.total })
        }
        stats={[
          { label: t("orders.statOverdue"), value: overdue, tone: overdue ? "late" : undefined },
          { label: t("orders.statConfirmedLate"), value: late, tone: late ? "late" : undefined },
          { label: t("orders.statHighRisk"), value: highRisk, tone: highRisk ? "risk" : undefined },
        ]}
      />
      <LinesTable lines={lines} asOf={asOf} toolbar={<FilterChips chips={chips} viewsKey="innova.views.orders" />} />
      <LineSheet />
    </div>
  );
}
