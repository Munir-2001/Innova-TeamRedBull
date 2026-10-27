import { KpiTilesSkeleton, TableSkeleton } from "@/components/data/skeletons";
import { Skeleton } from "@/components/ui/skeleton";

export default function Loading() {
  return (
    <div className="flex flex-col gap-8" aria-busy="true" aria-label="Loading">
      <Skeleton className="h-7 w-[min(48rem,100%)]" />
      <KpiTilesSkeleton />
      <div className="grid gap-6 lg:grid-cols-2">
        <TableSkeleton rows={5} columns={4} />
        <TableSkeleton rows={5} columns={4} />
      </div>
    </div>
  );
}
