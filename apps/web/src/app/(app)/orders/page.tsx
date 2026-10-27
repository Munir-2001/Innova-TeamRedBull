import type { Metadata } from "next";

import { LineSheet } from "@/components/line-detail/line-sheet";
import { LinesTable } from "@/components/lines/lines-table";
import { PageIntro } from "@/components/data/page-intro";
import { FilterChips, type ChipDef } from "@/components/table/filter-chips";
import { api } from "@/lib/api/client";
import { STATES } from "@/lib/api/schemas";
import { parseLineFilters } from "@/lib/filters";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { STATE_META } from "@/lib/state";

export const metadata: Metadata = { title: "Orders at risk" };

export default async function OrdersPage({ searchParams }: PageProps<"/orders">) {
  await requireAccess("/orders");
  const raw = await searchParams;
  const { asOf } = await getAsOf();
  const filters = parseLineFilters(raw);
  const [page, suppliers, planners] = await Promise.all([
    api.lines(asOf, filters),
    api.suppliers(asOf),
    api.planners(),
  ]);

  const lines = page.items;
  const overdue = lines.filter((l) => l.state === "overdue").length;
  const late = lines.filter((l) => l.state === "confirmed_late").length;
  const highRisk = lines.filter((l) => (l.risk.score ?? 0) >= 70).length;
  const groups = [...new Set(suppliers.items.map((s) => s.group))].sort();

  const chips: ChipDef[] = [
    {
      kind: "segmented",
      param: "scope",
      label: "Scope",
      defaultValue: "at_risk",
      options: [
        { value: "at_risk", label: "At risk" },
        { value: "open", label: "All open" },
      ],
    },
    {
      kind: "segmented",
      param: "horizon",
      label: "Horizon",
      defaultValue: "10",
      options: [
        { value: "5", label: "5 wd" },
        { value: "10", label: "10 wd" },
        { value: "20", label: "20 wd" },
      ],
    },
    {
      kind: "multi",
      param: "supplier",
      label: "Supplier",
      options: suppliers.items.map((s) => ({ value: s.account, label: s.name ?? s.account })),
    },
    { kind: "single", param: "group", label: "Group", options: groups.map((g) => ({ value: g, label: g })) },
    // Hidden until planner_assignment has rows (the ERP export has no planner field).
    ...(planners.items.length
      ? [
          {
            kind: "single",
            param: "planner",
            label: "Planner",
            options: planners.items.map((p) => ({ value: String(p.id), label: p.name })),
          } satisfies ChipDef,
        ]
      : []),
    {
      kind: "multi",
      param: "state",
      label: "State",
      options: STATES.filter((s) => s !== "received" && s !== "cancelled").map((s) => ({ value: s, label: STATE_META[s].label })),
    },
    {
      kind: "single",
      param: "risk",
      label: "Risk ≥",
      options: [
        { value: "40", label: "40" },
        { value: "60", label: "60" },
        { value: "80", label: "80" },
      ],
    },
  ];

  const scopeText = filters.scope === "at_risk" ? `at risk in the next ${filters.horizon_wd} wd` : "open";
  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={`${page.total} lines ${scopeText}.`}
        stats={[
          { label: "overdue", value: overdue, tone: overdue ? "late" : undefined },
          { label: "confirmed late", value: late, tone: late ? "late" : undefined },
          { label: "high risk", value: highRisk, tone: highRisk ? "risk" : undefined },
        ]}
      />
      <LinesTable lines={lines} asOf={asOf} toolbar={<FilterChips chips={chips} viewsKey="innova.views.orders" />} />
      <LineSheet />
    </div>
  );
}
