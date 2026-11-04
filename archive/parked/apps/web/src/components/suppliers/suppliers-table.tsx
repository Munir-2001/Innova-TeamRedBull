"use client";

import type { AppColumnDef } from "@/components/table/table-features";
import { useRouter } from "next/navigation";
import { useMemo } from "react";

import { lateTone, RateBar } from "@/components/data/rate-bar";
import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { DataTable } from "@/components/table/data-table";
import type { SupplierRow } from "@/lib/api/schemas";
import { formatNumber } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import type { T } from "@/lib/i18n/translate";

function wd(value: number | null, t: T) {
  if (value === null) return <span className="text-muted-foreground">—</span>;
  return <span className="font-mono">{formatNumber(value, t.locale, { minDigits: 1, maxDigits: 1 })} {t("unit.wd")}</span>;
}

function columns(t: T): AppColumnDef<SupplierRow>[] {
  return [
    {
      id: "supplier",
      header: t("suppliers.col.supplier"),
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
      meta: { label: t("suppliers.col.supplier"), hideable: false, className: "pl-4" },
    },
    { id: "group", header: t("suppliers.col.group"), accessorKey: "group", cell: ({ getValue }) => <span className="font-mono">{String(getValue())}</span>, size: 70, meta: { label: t("suppliers.col.group") } },
    { id: "open", header: t("suppliers.col.openLines"), accessorKey: "open_lines", size: 90, meta: { label: t("suppliers.col.openLines"), align: "right" }, cell: ({ getValue }) => <span className="font-mono">{formatNumber(Number(getValue()), t.locale)}</span> },
    {
      id: "at_risk",
      header: t("suppliers.col.atRisk"),
      accessorKey: "at_risk",
      size: 80,
      meta: { label: t("suppliers.col.atRisk"), align: "right" },
      cell: ({ getValue }) => {
        const n = Number(getValue());
        return <span className={n ? "font-mono text-risk" : "font-mono text-muted-foreground"}>{n}</span>;
      },
    },
    {
      id: "customers",
      header: t("suppliers.col.customers"),
      accessorKey: "customer_deliveries_affected",
      size: 120,
      meta: { label: t("suppliers.col.customersLabel"), align: "right" },
      cell: ({ getValue }) => {
        const n = Number(getValue());
        return <span className={n ? "font-mono text-late" : "font-mono text-muted-foreground"}>{n}</span>;
      },
    },
    {
      id: "late_rate",
      header: t("suppliers.col.lateRate"),
      accessorFn: (s) => s.late_rate ?? -1,
      cell: ({ row }) => <RateBar value={row.original.late_rate} tone={lateTone(row.original.late_rate)} label={t("suppliers.col.lateRate")} />,
      size: 140,
      meta: { label: t("suppliers.col.lateRate"), align: "right" },
    },
    { id: "reply", header: t("suppliers.col.reply"), accessorFn: (s) => s.median_reply_wd ?? 999, cell: ({ row }) => wd(row.original.median_reply_wd, t), size: 110, meta: { label: t("suppliers.col.replyLabel"), align: "right" } },
    { id: "confirm", header: t("suppliers.col.confirm"), accessorFn: (s) => s.confirmation_lag_wd ?? 999, cell: ({ row }) => wd(row.original.confirmation_lag_wd, t), size: 130, meta: { label: t("suppliers.col.confirm"), align: "right" } },
    { id: "warning", header: t("suppliers.col.warning"), accessorFn: (s) => s.warning_lead_wd ?? -1, cell: ({ row }) => wd(row.original.warning_lead_wd, t), size: 110, meta: { label: t("suppliers.col.warning"), align: "right" } },
    {
      id: "reliability",
      header: t("suppliers.col.reliability"),
      accessorFn: (s) => s.revised_promise_reliability ?? -1,
      cell: ({ row }) => <RateBar value={row.original.revised_promise_reliability} tone="ok" label={t("suppliers.col.reliability")} />,
      size: 190,
      meta: { label: t("suppliers.col.reliability"), align: "right" },
    },
  ];
}

export function SuppliersTable({ suppliers }: { suppliers: SupplierRow[] }) {
  const router = useRouter();
  const href = useAsOfHref();
  const t = useT();
  const cols = useMemo(() => columns(t), [t]);
  return (
    <DataTable
      data={suppliers}
      columns={cols}
      getRowId={(s) => s.account}
      ariaLabel={t("suppliers.title")}
      onOpen={(s) => router.push(href(`/suppliers/${s.account}`))}
      initialSorting={[{ id: "at_risk", desc: true }]}
      rowTone={(s) => (s.at_risk > 0 ? "risk" : null)}
      itemLabel={{ one: t("suppliers.one"), other: t("suppliers.other") }}
    />
  );
}
