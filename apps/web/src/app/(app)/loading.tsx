import { KpiTilesSkeleton, TableSkeleton } from "@/components/data/skeletons";
import { Skeleton } from "@/components/ui/skeleton";
import { getT } from "@/lib/i18n/server";

export default async function Loading() {
  const t = await getT();
  return (
    <div className="flex flex-col gap-8" aria-busy="true" aria-label={t("loading")}>
      <Skeleton className="h-7 w-[min(48rem,100%)]" />
      <KpiTilesSkeleton />
      <div className="grid gap-6 lg:grid-cols-2">
        <TableSkeleton rows={5} columns={4} />
        <TableSkeleton rows={5} columns={4} />
      </div>
    </div>
  );
}
