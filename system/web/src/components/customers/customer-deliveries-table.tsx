"use client";

import type { AppColumnDef } from "@/components/table/table-features";
import { useRouter } from "next/navigation";
import { useMemo } from "react";

import { GapBadge } from "@/components/data/gap-badge";
import { RelDate } from "@/components/data/rel-date";
import { StatePill } from "@/components/data/state";
import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { DataTable } from "@/components/table/data-table";
import type { CustomerDelivery } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";
import type { T } from "@/lib/i18n/translate";
import { STATES_ORDER } from "@/lib/state-order";
import { gapTone, STATE_META } from "@/lib/state";

function columns(asOf: string, t: T): AppColumnDef<CustomerDelivery>[] {
  return [
    {
      id: "due",
      header: t("customers.col.due"),
      accessorFn: (c) => c.due ?? "9999",
      cell: ({ row }) => <RelDate date={row.original.due} asOf={asOf} emphasis />,
      size: 150,
      meta: { label: t("customers.col.due"), hideable: false, className: "pl-4" },
    },
    {
      id: "customer_line",
      header: t("customers.col.customerLine"),
      accessorKey: "customer_line",
      cell: ({ row }) => (
        <div className="flex min-w-0 flex-col">
          <span className="font-mono text-sm">{row.original.customer_line}</span>
          <span className="font-mono text-xs text-muted-foreground">{row.original.customer.name ?? row.original.customer.account}</span>
        </div>
      ),
      size: 190,
      meta: { label: t("customers.col.customerLine"), hideable: false },
    },
    {
      id: "product",
      header: t("customers.col.product"),
      accessorKey: "product",
      cell: ({ getValue }) => <span className="font-mono text-sm">{String(getValue()) || "—"}</span>,
      size: 150,
      meta: { label: t("customers.col.product") },
    },
    {
      id: "state",
      header: t("customers.col.state"),
      accessorFn: (c) => STATES_ORDER.indexOf(c.worst_state),
      cell: ({ row }) => <StatePill state={row.original.worst_state} />,
      size: 170,
      meta: { label: t("customers.col.stateLabel") },
    },
    {
      id: "gap",
      header: t("customers.col.gap"),
      accessorFn: (c) => c.worst_gap_wd ?? -999,
      cell: ({ row }) => <GapBadge gapWd={row.original.worst_gap_wd} />,
      size: 90,
      meta: { label: t("customers.col.gap"), align: "right" },
    },
    {
      id: "lines",
      header: t("customers.col.lines"),
      accessorKey: "lines_at_risk",
      cell: ({ row }) => (
        <div className="flex min-w-0 items-center gap-2">
          <span className="font-mono text-sm tabular-nums">{row.original.lines_at_risk}</span>
          <span className="truncate font-mono text-xs text-muted-foreground">
            {row.original.lines.map((l) => l.display).join(", ")}
          </span>
        </div>
      ),
      size: 260,
      meta: { label: t("customers.col.lines") },
    },
  ];
}

export function CustomerDeliveriesTable({ items, asOf }: { items: CustomerDelivery[]; asOf: string }) {
  const router = useRouter();
  const href = useAsOfHref();
  const t = useT();
  const cols = useMemo(() => columns(asOf, t), [asOf, t]);
  return (
    <DataTable
      data={items}
      columns={cols}
      getRowId={(c) => c.customer_line}
      ariaLabel={t("customers.tableLabel")}
      onOpen={(c) => c.lines[0] && router.push(href(`/orders?scope=open&line=${c.lines[0].key}`))}
      initialSorting={[{ id: "due", desc: false }]}
      rowTone={(c) => (STATE_META[c.worst_state].tone === "late" || gapTone(c.worst_gap_wd) === "late" ? "late" : "risk")}
      itemLabel={{ one: t("customers.line.one"), other: t("customers.line.other") }}
    />
  );
}
