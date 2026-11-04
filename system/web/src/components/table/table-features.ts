import {
  columnSizingFeature,
  columnVisibilityFeature,
  createSortedRowModel,
  rowSortingFeature,
  sortFns,
  tableFeatures,
  type ColumnDef,
  type RowData,
} from "@tanstack/react-table";

export type AppColumnMeta = {
  label?: string;
  align?: "left" | "right";
  className?: string;
  hideable?: boolean;
  /** Pinned to the left while the table scrolls horizontally (offset in px). */
  stickyLeft?: number;
};

/** One stable feature set for every DataTable (module scope, as v9 requires). */
export const appTableFeatures = tableFeatures({
  columnSizingFeature,
  columnVisibilityFeature,
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns,
  columnMeta: {} as AppColumnMeta,
});

export type AppTableFeatures = typeof appTableFeatures;
export type AppColumnDef<T extends RowData> = ColumnDef<AppTableFeatures, T>;
