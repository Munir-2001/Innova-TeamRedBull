"use client";

import { useSearchParams } from "next/navigation";
import { useMemo } from "react";

import { EmptyState } from "@/components/data/empty-state";
import { DataTable } from "@/components/table/data-table";
import type { LineRow } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";
import { STATE_META } from "@/lib/state";

import { setSearchParam } from "@/lib/url-state";

import { lineColumns } from "./line-columns";

export function LinesTable({
  lines,
  asOf,
  toolbar,
  emptyTitle,
  maxHeight,
}: {
  lines: LineRow[];
  asOf: string;
  toolbar?: React.ReactNode;
  emptyTitle?: string;
  maxHeight?: string;
}) {
  const t = useT();
  const params = useSearchParams();
  const columns = useMemo(() => lineColumns(asOf, t), [asOf, t]);

  const open = (line: LineRow) => setSearchParam("line", line.key);

  return (
    <DataTable
      data={lines}
      columns={columns}
      getRowId={(l) => l.key}
      ariaLabel={t("lines.ariaLabel")}
      onOpen={open}
      selectedId={params.get("line")}
      rowTone={(l) => (STATE_META[l.state].tone === "idle" ? null : STATE_META[l.state].tone)}
      toolbar={toolbar}
      empty={<EmptyState title={emptyTitle ?? t("lines.emptyTitle")} description={t("lines.emptyHint")} />}
      maxHeight={maxHeight}
    />
  );
}
