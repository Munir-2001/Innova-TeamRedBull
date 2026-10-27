import { CardsSkeleton, PageHeaderSkeleton } from "@/components/data/skeletons";

export default function Loading() {
  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6" aria-busy="true" aria-label="Loading">
      <PageHeaderSkeleton />
      <CardsSkeleton count={4} />
    </div>
  );
}
