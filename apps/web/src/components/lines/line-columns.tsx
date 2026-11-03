"use client";

import type { AppColumnDef } from "@/components/table/table-features";
import { FactoryIcon, MailIcon, MailOpenIcon } from "lucide-react";

import { GapBadge } from "@/components/data/gap-badge";
import { RelDate } from "@/components/data/rel-date";
import { RiskBar } from "@/components/data/risk-bar";
import { StateDot } from "@/components/data/state";
import { formatDate, formatNumber } from "@/lib/format";
import type { LineRow } from "@/lib/api/schemas";
import type { T } from "@/lib/i18n/translate";
import { STATE_META, STATES_ORDER } from "@/lib/state-order";

import { LineRowActions } from "./line-row-actions";

export function supplierLabel(s: LineRow["supplier"]): string {
  return s.name ?? s.account;
}

export function lineColumns(asOf: string, t: T): AppColumnDef<LineRow>[] {
  return [
    {
      id: "state",
      header: () => <span className="sr-only">{t("lines.col.state")}</span>,
      accessorFn: (r) => STATES_ORDER.indexOf(r.state),
      cell: ({ row }) => <StateDot state={row.original.state} />,
      size: 36,
      meta: { label: t("lines.col.state"), hideable: false, className: "pl-4 pr-0", stickyLeft: 0 },
    },
    {
      id: "line",
      header: t("lines.col.line"),
      accessorKey: "display",
      cell: ({ row }) => (
        <a
          href={`?line=${row.original.key}`}
          tabIndex={-1}
          onClick={(e) => e.preventDefault()}
          className="font-mono text-sm whitespace-nowrap hover:underline"
        >
          {row.original.display}
        </a>
      ),
      size: 116,
      meta: { label: t("lines.col.line"), hideable: false, stickyLeft: 36 },
    },
    {
      id: "supplier",
      header: t("lines.col.supplier"),
      accessorFn: (r) => supplierLabel(r.supplier),
      cell: ({ row }) => (
        <div className="flex max-w-40 min-w-0 flex-col">
          <span className="truncate">{supplierLabel(row.original.supplier)}</span>
          {row.original.supplier.name ? (
            <span className="font-mono text-xs text-muted-foreground">{row.original.supplier.account}</span>
          ) : null}
        </div>
      ),
      size: 170,
      meta: { label: t("lines.col.supplier") },
    },
    {
      id: "item",
      header: t("lines.col.item"),
      accessorFn: (r) => r.item.code,
      cell: ({ row }) => (
        <div className="flex max-w-44 min-w-0 flex-col">
          <span className="font-mono text-sm">{row.original.item.code}</span>
          {row.original.item.description ? (
            <span className="truncate text-xs text-muted-foreground">{row.original.item.description}</span>
          ) : null}
        </div>
      ),
      size: 180,
      meta: { label: t("lines.col.item") },
    },
    {
      id: "qty",
      header: t("lines.col.qty"),
      accessorKey: "qty",
      cell: ({ row }) => <span className="font-mono">{formatNumber(row.original.qty, t.locale)}</span>,
      size: 70,
      meta: { label: t("lines.col.qty"), align: "right" },
    },
    {
      id: "need",
      header: t("lines.col.need"),
      accessorKey: "need_date",
      cell: ({ row }) => <RelDate date={row.original.need_date} asOf={asOf} emphasis />,
      size: 140,
      meta: { label: t("lines.col.need") },
    },
    {
      id: "promise",
      header: t("lines.col.promise"),
      accessorFn: (r) => r.promise.date ?? "9999",
      cell: ({ row }) => <RelDate date={row.original.promise.date} asOf={asOf} previous={row.original.promise.previous} />,
      size: 150,
      meta: { label: t("lines.col.promise") },
    },
    {
      id: "gap",
      header: t("lines.col.gap"),
      accessorFn: (r) => r.gap_wd ?? -999,
      cell: ({ row }) => <GapBadge gapWd={row.original.gap_wd} />,
      size: 76,
      meta: { label: t("lines.col.gap"), align: "right", className: "whitespace-nowrap" },
    },
    {
      id: "risk",
      header: t("lines.col.risk"),
      accessorFn: (r) => r.risk.score ?? -1,
      cell: ({ row }) => <RiskBar score={row.original.risk.score} reason={row.original.risk.reasons[0]?.text} className="w-44" />,
      size: 196,
      meta: { label: t("lines.col.risk") },
    },
    {
      id: "downstream",
      header: t("lines.col.impact"),
      // Sort by the earliest customer due date affected; lines without impact go last.
      accessorFn: (r) => r.downstream.earliest_customer_due ?? (r.downstream.prod_orders ? "9998" : "9999"),
      cell: ({ row }) => {
        const d = row.original.downstream;
        if (!d.prod_orders && !d.customer_lines) return <span className="text-muted-foreground">—</span>;
        return (
          <div className="flex min-w-0 flex-col">
            <span className="inline-flex items-center gap-1.5 text-sm whitespace-nowrap">
              <FactoryIcon className="size-3.5 text-muted-foreground" strokeWidth={1.5} aria-hidden />
              <span className="tabular-nums">
                {t("lines.impactCounts", { cust: d.customer_lines, prod: d.prod_orders })}
              </span>
            </span>
            {d.earliest_customer_due ? (
              <span className="text-xs text-muted-foreground tabular-nums">
                {t("lines.customerDue", { date: formatDate(d.earliest_customer_due) })}
              </span>
            ) : null}
          </div>
        );
      },
      size: 150,
      meta: { label: t("lines.col.impact") },
    },
    {
      id: "last_email",
      header: t("lines.col.lastEmail"),
      accessorFn: (r) => r.last_email?.sent_at ?? "",
      cell: ({ row }) => {
        const e = row.original.last_email;
        if (!e) return <span className="text-muted-foreground">—</span>;
        const Icon = e.direction === "supplier_to_innova" ? MailOpenIcon : MailIcon;
        return (
          <span className="flex max-w-56 min-w-0 items-center gap-1.5 text-sm text-muted-foreground">
            <Icon className="size-3.5 shrink-0" strokeWidth={1.5} aria-label={e.direction === "supplier_to_innova" ? t("lines.fromSupplier") : t("lines.fromInnova")} />
            <span className="truncate">{e.summary ?? "—"}</span>
          </span>
        );
      },
      size: 230,
      enableSorting: false,
      meta: { label: t("lines.col.lastEmail") },
    },
    {
      id: "actions",
      header: () => <span className="sr-only">{t("lines.col.actions")}</span>,
      cell: ({ row }) => <LineRowActions line={row.original} />,
      size: 104,
      enableSorting: false,
      meta: { label: t("lines.col.actions"), hideable: false, className: "pr-3" },
    },
  ];
}

export { STATE_META };
