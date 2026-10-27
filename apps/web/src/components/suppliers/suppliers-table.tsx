"use client";

import type { AppColumnDef } from "@/components/table/table-features";
import { useRouter } from "next/navigation";
import { useMemo } from "react";

import { lateTone, RateBar } from "@/components/data/rate-bar";
import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { DataTable } from "@/components/table/data-table";
import type { SupplierRow } from "@/lib/api/schemas";

function wd(value: number | null) {
  return value === null ? <span className="text-muted-foreground">—</span> : <span className="font-mono">{value.toFixed(1)} wd</span>;
}

function columns(): AppColumnDef<SupplierRow>[] {
  return [
    {
      id: "supplier",
      header: "Supplier",
      accessorFn: (s) => s.name ?? s.account,
      cell: ({ row }) => (
        <div className="flex min-w-0 flex-col">
          <a href={`/suppliers/${row.original.account}`} tabIndex={-1} onClick={(e) => e.preventDefault()} className="truncate font-medium hover:underline">
            {row.original.name ?? row.original.account}
          </a>
          <span className="font-mono text-xs text-muted-foreground">{row.original.account}</span>
        </div>
      ),
      size: 240,
      meta: { label: "Supplier", hideable: false, className: "pl-4" },
    },
    { id: "group", header: "Group", accessorKey: "group", cell: ({ getValue }) => <span className="font-mono">{String(getValue())}</span>, size: 70, meta: { label: "Group" } },
    { id: "open", header: "Open lines", accessorKey: "open_lines", size: 90, meta: { label: "Open lines", align: "right" }, cell: ({ getValue }) => <span className="font-mono">{Number(getValue())}</span> },
    {
      id: "at_risk",
      header: "At risk",
      accessorKey: "at_risk",
      size: 80,
      meta: { label: "At risk", align: "right" },
      cell: ({ getValue }) => {
        const n = Number(getValue());
        return <span className={n ? "font-mono text-risk" : "font-mono text-muted-foreground"}>{n}</span>;
      },
    },
    {
      id: "customers",
      header: "Customer deliveries",
      accessorKey: "customer_deliveries_affected",
      size: 120,
      meta: { label: "Customer deliveries affected", align: "right" },
      cell: ({ getValue }) => {
        const n = Number(getValue());
        return <span className={n ? "font-mono text-late" : "font-mono text-muted-foreground"}>{n}</span>;
      },
    },
    {
      id: "late_rate",
      header: "Late rate",
      accessorFn: (s) => s.late_rate ?? -1,
      cell: ({ row }) => <RateBar value={row.original.late_rate} tone={lateTone(row.original.late_rate)} label="Late rate" />,
      size: 140,
      meta: { label: "Late rate", align: "right" },
    },
    { id: "reply", header: "Median reply", accessorFn: (s) => s.median_reply_wd ?? 999, cell: ({ row }) => wd(row.original.median_reply_wd), size: 110, meta: { label: "Median reply time", align: "right" } },
    { id: "confirm", header: "Confirmation lag", accessorFn: (s) => s.confirmation_lag_wd ?? 999, cell: ({ row }) => wd(row.original.confirmation_lag_wd), size: 130, meta: { label: "Confirmation lag", align: "right" } },
    { id: "warning", header: "Warning lead", accessorFn: (s) => s.warning_lead_wd ?? -1, cell: ({ row }) => wd(row.original.warning_lead_wd), size: 110, meta: { label: "Warning lead", align: "right" } },
    {
      id: "reliability",
      header: "Revised-promise reliability",
      accessorFn: (s) => s.revised_promise_reliability ?? -1,
      cell: ({ row }) => <RateBar value={row.original.revised_promise_reliability} tone="ok" label="Revised-promise reliability" />,
      size: 190,
      meta: { label: "Revised-promise reliability", align: "right" },
    },
  ];
}

export function SuppliersTable({ suppliers }: { suppliers: SupplierRow[] }) {
  const router = useRouter();
  const href = useAsOfHref();
  const cols = useMemo(() => columns(), []);
  return (
    <DataTable
      data={suppliers}
      columns={cols}
      getRowId={(s) => s.account}
      ariaLabel="Suppliers"
      onOpen={(s) => router.push(href(`/suppliers/${s.account}`))}
      initialSorting={[{ id: "at_risk", desc: true }]}
      rowTone={(s) => (s.at_risk > 0 ? "risk" : null)}
      itemLabel="supplier"
    />
  );
}
