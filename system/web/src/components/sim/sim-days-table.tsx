"use client";

import { useRouter } from "next/navigation";
import { useMemo, useTransition } from "react";
import { toast } from "sonner";

import { setSimClock } from "@/app/(app)/simulation/actions";
import { DataTable } from "@/components/table/data-table";
import type { AppColumnDef } from "@/components/table/table-features";
import { Button } from "@/components/ui/button";
import type { SimDay } from "@/lib/api/sim";
import { formatDate } from "@/lib/format";
import { urgencyLabel } from "@/lib/events";
import { useT } from "@/lib/i18n/client";
import type { T } from "@/lib/i18n/translate";
import { simRows, type SimRow } from "@/lib/sim";

function count(id: keyof SimDay, header: string): AppColumnDef<SimRow> {
  return {
    id,
    header,
    accessorKey: id,
    cell: ({ getValue }) => <span className="font-mono text-sm tabular-nums">{String(getValue())}</span>,
    size: 110,
    meta: { label: header, align: "right" },
  };
}

function columns(t: T, go: (day: string) => void, pending: boolean): AppColumnDef<SimRow>[] {
  return [
    {
      id: "day",
      header: t("sim.col.day"),
      accessorKey: "day",
      cell: ({ row }) => (
        <span className="font-mono text-sm tabular-nums">
          {formatDate(row.original.day)}
          {row.original.isClock ? <span className="ml-2 text-xs text-muted-foreground">{t("sim.clock")}</span> : null}
        </span>
      ),
      size: 200,
      meta: { label: t("sim.col.day"), hideable: false, className: "pl-4" },
    },
    count("emails", t("sim.col.emails")),
    count("events", t("sim.col.events")),
    count("high", urgencyLabel("High", t)),
    count("medium", urgencyLabel("Medium", t)),
    count("low", urgencyLabel("Low", t)),
    count("link_by_hand", t("sim.col.byHand")),
    {
      id: "go",
      header: "",
      cell: ({ row }) => (
        <Button
          variant="outline"
          size="xs"
          disabled={pending || row.original.isClock}
          title={t("sim.goTitle", { date: formatDate(row.original.day) })}
          onClick={(event) => {
            event.stopPropagation();
            go(row.original.day);
          }}
        >
          {t("sim.go")}
        </Button>
      ),
      size: 90,
      enableSorting: false,
      meta: { label: t("sim.go"), hideable: false, align: "right" },
    },
  ];
}

/** Per-day counts of the simulation; "Go" sets the simulated day and opens Today on it. */
export function SimDaysTable({ days, clockDay }: { days: SimDay[]; clockDay: string }) {
  const t = useT();
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const rows = useMemo(() => simRows(days, clockDay), [days, clockDay]);
  const cols = useMemo(() => {
    const go = (day: string) =>
      startTransition(async () => {
        const result = await setSimClock(day);
        if (!result.ok) {
          toast.error(result.error);
          return;
        }
        router.push("/");
        router.refresh();
      });
    return columns(t, go, pending);
  }, [t, pending, router]);
  return (
    <DataTable
      data={rows}
      columns={cols}
      getRowId={(d) => d.day}
      ariaLabel={t("sim.table")}
      initialSorting={[{ id: "day", desc: false }]}
      selectedId={clockDay}
      itemLabel={{ one: t("sim.day.one"), other: t("sim.day.other") }}
      maxHeight="calc(100dvh - 420px)"
    />
  );
}
