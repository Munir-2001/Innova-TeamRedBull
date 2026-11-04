import { CardsSkeleton, PageHeaderSkeleton } from "@/components/data/skeletons";
import { getT } from "@/lib/i18n/server";

export default async function Loading() {
  const t = await getT();
  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6" aria-busy="true" aria-label={t("loading")}>
      <PageHeaderSkeleton />
      <CardsSkeleton count={4} />
    </div>
  );
}
