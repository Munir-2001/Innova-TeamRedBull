import { ArrowLeftIcon } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { LineDetailView } from "@/components/line-detail/line-detail-view";
import { api, NotFoundError } from "@/lib/api/client";
import { withAsOf } from "@/lib/asof";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("line.title") };
}

export default async function LinePage({ params }: PageProps<"/orders/[key]">) {
  await requireAccess("/orders");
  const { key } = await params;
  if (!/^[\w.-]{1,40}$/.test(key)) notFound();
  const { asOf, today } = await getAsOf();
  const t = await getT();
  const line = await api.line(asOf, key).catch((error: unknown) => {
    if (error instanceof NotFoundError) notFound();
    throw error;
  });
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <Link href={withAsOf("/orders", asOf, today)} className="inline-flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeftIcon className="size-3.5" /> {t("line.back")}
      </Link>
      <LineDetailView line={line} asOf={asOf} />
    </div>
  );
}
