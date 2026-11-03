import { PageHeaderSkeleton, TableSkeleton } from "@/components/data/skeletons";
import { getT } from "@/lib/i18n/server";

export default async function Loading() {
  const t = await getT();
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label={t("orders.loading")}>
      <PageHeaderSkeleton />
      <TableSkeleton rows={12} columns={9} />
    </div>
  );
}
