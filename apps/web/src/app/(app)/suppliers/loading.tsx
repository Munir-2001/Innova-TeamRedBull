import { PageHeaderSkeleton, TableSkeleton } from "@/components/data/skeletons";

export default function Loading() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading">
      <PageHeaderSkeleton />
      <TableSkeleton rows={12} columns={9} />
    </div>
  );
}
