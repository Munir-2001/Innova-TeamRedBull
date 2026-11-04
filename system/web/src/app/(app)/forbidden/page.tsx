import type { Metadata } from "next";
import Link from "next/link";

import { getT } from "@/lib/i18n/server";
import { requireUser } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("title.forbidden") };
}

export default async function ForbiddenPage() {
  const user = await requireUser();
  const t = await getT();
  return (
    <section className="flex flex-col gap-2">
      <p className="text-sm text-muted-foreground">
        {t("forbidden.text", { role: user.role })}
      </p>
      <Link href="/" className="text-sm underline underline-offset-4">
        {t("forbidden.back")}
      </Link>
    </section>
  );
}
