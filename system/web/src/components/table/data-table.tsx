"use client";

import { flexRender, useTable, type ColumnVisibilityState, type RowData, type SortingState } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDownIcon, ArrowUpIcon, Columns3Icon } from "lucide-react";
import { useId, useRef, useState } from "react";

import { useT } from "@/lib/i18n/client";

import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { TONE_CLASS, type Tone } from "@/lib/state";
import { cn } from "@/lib/utils";

import { appTableFeatures, type AppColumnDef } from "./table-features";

export const ROW_HEIGHT = 48;
const OVERSCAN = 12;

export function nextIndex(current: number, key: string, count: number): number | null {
  if (count === 0) return null;
  if (key === "j" || key === "ArrowDown") return Math.min(count - 1, current + 1);
  if (key === "k" || key === "ArrowUp") return Math.max(0, current - 1);
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
}

export type DataTableProps<T extends RowData> = {
  data: T[];
  columns: AppColumnDef<T>[];
  getRowId: (row: T) => string;
  ariaLabel: string;
  onOpen?: (row: T) => void;
  rowTone?: (row: T) => Tone | null;
  selectedId?: string | null;
  initialSorting?: SortingState;
  initialHidden?: ColumnVisibilityState;
  toolbar?: React.ReactNode;
  empty?: React.ReactNode;
  maxHeight?: string;
  /** Noun for the row count, e.g. "line" / "supplier". */
  /** What a row is, singular and plural, in the UI language (default: PO line). */
  itemLabel?: { one: string; other: string };
};

/** Dense-but-airy table: sticky header, tabular numbers, virtualised rows, j/k/enter. */
export function DataTable<T extends RowData>({
  data,
  columns,
  getRowId,
  ariaLabel,
  onOpen,
  rowTone,
  selectedId,
  initialSorting = [],
  initialHidden = {},
  toolbar,
  empty,
  maxHeight = "calc(100dvh - 260px)",
  itemLabel: itemLabelProp,
}: DataTableProps<T>) {
  const t = useT();
  const itemLabel = itemLabelProp ?? { one: t("table.line.one"), other: t("table.line.other") };
  const idBase = useId();
  const [sorting, setSorting] = useState<SortingState>(initialSorting);
  const [visibility, setVisibility] = useState<ColumnVisibilityState>(initialHidden);
  const [active, setActive] = useState(0);
  const scrollRef = useRef<HTMLDivElement>(null);

  const table = useTable({
    features: appTableFeatures,
    data,
    columns,
    getRowId,
    state: { sorting, columnVisibility: visibility },
    onSortingChange: setSorting,
    onColumnVisibilityChange: setVisibility,
  });
  const rows = table.getRowModel().rows;
  // eslint-disable-next-line react-hooks/incompatible-library -- TanStack Virtual returns non-memoizable functions; this component opts out of compiler memoization
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: OVERSCAN,
    initialRect: { width: 1200, height: 800 },
    scrollPaddingStart: 36, // sticky header height
    getItemKey: (index) => rows[index]?.id ?? index,
  });
  const items = virtualizer.getVirtualItems();
  const padTop = items.length ? items[0].start : 0;
  const padBottom = items.length ? virtualizer.getTotalSize() - items[items.length - 1].end : 0;
  const visibleColumns = table.getVisibleLeafColumns().length;
  const activeIndex = Math.min(active, Math.max(0, rows.length - 1));

  function onKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.target !== event.currentTarget) return;
    const next = nextIndex(activeIndex, event.key, rows.length);
    if (next !== null) {
      event.preventDefault();
      setActive(next);
      virtualizer.scrollToIndex(next, { align: "auto" });
    } else if (event.key === "Enter" && rows[activeIndex] && onOpen) {
      event.preventDefault();
      onOpen(rows[activeIndex].original);
    }
  }

  const hideable = table.getAllLeafColumns().filter((c) => c.columnDef.meta?.hideable !== false && c.getCanHide());

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-1 flex-wrap items-center gap-2">{toolbar}</div>
        <span className="text-sm text-muted-foreground tabular-nums">
          {t("table.count", { n: rows.length, label: rows.length === 1 ? itemLabel.one : itemLabel.other })}
        </span>
        <DropdownMenu>
          <DropdownMenuTrigger
            aria-label={t("table.chooseColumns")}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-2.5 text-sm font-medium shadow-xs transition-colors hover:bg-accent"
          >
            <Columns3Icon className="size-3.5" strokeWidth={1.5} aria-hidden />
            {t("table.columns")}
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-48">
            <DropdownMenuGroup>
              <DropdownMenuLabel>{t("table.showColumns")}</DropdownMenuLabel>
              {hideable.map((column) => (
                <DropdownMenuCheckboxItem
                  key={column.id}
                  checked={column.getIsVisible()}
                  onCheckedChange={(value) => column.toggleVisibility(Boolean(value))}
                >
                  {column.columnDef.meta?.label ?? column.id}
                </DropdownMenuCheckboxItem>
              ))}
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <div className="overflow-hidden rounded-xl border bg-card shadow-xs">
        <span id={`${idBase}-hint`} className="sr-only">
          {t("table.hint")}
        </span>
        <div ref={scrollRef} className="relative overflow-auto" style={{ maxHeight }}>
          <table
            role="grid"
            tabIndex={0}
            aria-label={ariaLabel}
            aria-describedby={`${idBase}-hint`}
            aria-rowcount={rows.length + 1}
            aria-activedescendant={rows[activeIndex] ? `${idBase}-r${activeIndex}` : undefined}
            onKeyDown={onKeyDown}
            className="w-full border-separate border-spacing-0 text-sm focus-visible:outline-2 focus-visible:-outline-offset-2"
          >
            <thead className="sticky top-0 z-10 bg-card">
              {table.getHeaderGroups().map((group) => (
                <tr key={group.id} aria-rowindex={1}>
                  {group.headers.map((header) => {
                    const meta = header.column.columnDef.meta;
                    const sorted = header.column.getIsSorted();
                    return (
                      <th
                        key={header.id}
                        scope="col"
                        aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}
                        style={{
                          width: header.getSize(),
                          minWidth: header.getSize(),
                          ...(meta?.stickyLeft !== undefined ? { left: meta.stickyLeft } : {}),
                        }}
                        className={cn(
                          "h-10 border-b bg-card px-3 text-xs font-medium whitespace-nowrap text-muted-foreground",
                          meta?.stickyLeft !== undefined && "sticky z-20",
                          meta?.align === "right" ? "text-right" : "text-left",
                          meta?.className,
                        )}
                      >
                        {header.isPlaceholder ? null : header.column.getCanSort() ? (
                          <button
                            type="button"
                            onClick={header.column.getToggleSortingHandler()}
                            className={cn(
                              "inline-flex items-center gap-1 hover:text-foreground",
                              meta?.align === "right" && "flex-row-reverse",
                            )}
                          >
                            {flexRender(header.column.columnDef.header, header.getContext())}
                            {sorted === "asc" ? <ArrowUpIcon className="size-3" /> : null}
                            {sorted === "desc" ? <ArrowDownIcon className="size-3" /> : null}
                          </button>
                        ) : (
                          flexRender(header.column.columnDef.header, header.getContext())
                        )}
                      </th>
                    );
                  })}
                </tr>
              ))}
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={visibleColumns}>{empty}</td>
                </tr>
              ) : null}
              {padTop > 0 ? (
                <tr aria-hidden>
                  <td colSpan={visibleColumns} style={{ height: padTop }} />
                </tr>
              ) : null}
              {items.map((item) => {
                const row = rows[item.index];
                const tone = rowTone?.(row.original) ?? null;
                const selected = selectedId === row.id;
                const isActive = item.index === activeIndex;
                return (
                  <tr
                    key={row.id}
                    id={`${idBase}-r${item.index}`}
                    aria-rowindex={item.index + 2}
                    data-index={item.index}
                    data-active={isActive || undefined}
                    aria-selected={selected || undefined}
                    onClick={() => {
                      setActive(item.index);
                      onOpen?.(row.original);
                    }}
                    className={cn(
                      "group/row cursor-pointer transition-colors hover:bg-muted/60",
                      selected && "bg-selected",
                      isActive && "[&>td]:bg-muted/40 in-focus-visible:[&>td:first-child]:shadow-[inset_2px_0_0_var(--primary)]",
                    )}
                    style={{ height: ROW_HEIGHT }}
                  >
                    {row.getVisibleCells().map((cell, index) => {
                      const meta = cell.column.columnDef.meta;
                      return (
                        <td
                          key={cell.id}
                          style={meta?.stickyLeft !== undefined ? { left: meta.stickyLeft } : undefined}
                          className={cn(
                            "border-b px-3 align-middle",
                            meta?.stickyLeft !== undefined && "sticky z-[1] bg-card group-hover/row:bg-[color-mix(in_oklab,var(--muted)_60%,var(--card))] group-aria-selected/row:bg-selected",
                            meta?.align === "right" && "text-right tabular-nums",
                            index === 0 &&
                              tone &&
                              cn("relative before:absolute before:inset-y-0 before:left-0 before:w-[3px]", TONE_CLASS[tone].stripe),
                            meta?.className,
                          )}
                        >
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
              {padBottom > 0 ? (
                <tr aria-hidden>
                  <td colSpan={visibleColumns} style={{ height: padBottom }} />
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
