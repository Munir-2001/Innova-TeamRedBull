import type { Metadata } from "next";

import { PageIntro } from "@/components/data/page-intro";
import { InboxList } from "@/components/inbox/inbox-list";
import { api } from "@/lib/api/client";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("inbox.title") };
}

export default async function InboxPage() {
  await requireAccess("/inbox");
  const { asOf } = await getAsOf();
  const t = await getT();
  const inbox = await api.inbox(asOf);
  const items = inbox.items;
  const old = items.filter((i) => i.age_wd >= 3).length;
  const suppliers = new Set(items.map((i) => i.line.supplier.account)).size;
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageIntro
        sentence={items.length ? t("inbox.intro", { n: items.length }) : t("inbox.introNone")}
        stats={[
          { label: t("inbox.suppliers"), value: suppliers },
          { label: t("inbox.waiting3"), value: old, tone: old ? "late" : undefined },
        ]}
      />
      <InboxList items={items} />
    </div>
  );
}
