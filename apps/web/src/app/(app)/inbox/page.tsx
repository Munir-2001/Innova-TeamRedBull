import type { Metadata } from "next";

import { PageIntro } from "@/components/data/page-intro";
import { InboxList } from "@/components/inbox/inbox-list";
import { api } from "@/lib/api/client";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export const metadata: Metadata = { title: "Inbox" };

export default async function InboxPage() {
  await requireAccess("/inbox");
  const { asOf } = await getAsOf();
  const inbox = await api.inbox(asOf);
  const items = inbox.items;
  const old = items.filter((i) => i.age_wd >= 3).length;
  const suppliers = new Set(items.map((i) => i.line.supplier.account)).size;
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageIntro
        sentence={items.length ? `${items.length} supplier threads waiting for our answer.` : "No supplier is waiting for our answer."}
        stats={[
          { label: "suppliers", value: suppliers },
          { label: "waiting 3 wd or more", value: old, tone: old ? "late" : undefined },
        ]}
      />
      <InboxList items={items} asOf={asOf} />
    </div>
  );
}
