"use client";

import { useSearchParams } from "next/navigation";
import { useMemo } from "react";

import { EmptyState } from "@/components/data/empty-state";
import { DataTable } from "@/components/table/data-table";
import type { LineRow } from "@/lib/api/schemas";
import { STATE_META } from "@/lib/state";

import { setSearchParam } from "@/lib/url-state";

import { lineColumns } from "./line-columns";

export function LinesTable({
  lines,
  asOf,
  toolbar,
  emptyTitle = "Nothing at risk in the next 10 working days",
  maxHeight,
}: {
  lines: LineRow[];
  asOf: string;
  toolbar?: React.ReactNode;
  emptyTitle?: string;
  maxHeight?: string;
}) {
  const params = useSearchParams();
  const columns = useMemo(() => lineColumns(asOf), [asOf]);

  const open = (line: LineRow) => setSearchParam("line", line.key);

  return (
    <DataTable
      data={lines}
      columns={columns}
      getRowId={(l) => l.key}
      ariaLabel="PO lines"
      onOpen={open}
      selectedId={params.get("line")}
      rowTone={(l) => (STATE_META[l.state].tone === "idle" ? null : STATE_META[l.state].tone)}
      toolbar={toolbar}
      empty={<EmptyState title={emptyTitle} description="Change the horizon or filters to see more lines." />}
      maxHeight={maxHeight}
    />
  );
}
