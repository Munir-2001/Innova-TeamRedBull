import type { Metadata } from "next";
import Link from "next/link";

import { PageIntro } from "@/components/data/page-intro";
import { EmptyState } from "@/components/data/empty-state";
import type { ComposerDraft } from "@/components/followups/composer";
import { DraftCard } from "@/components/followups/draft-card";
import { FollowupsBoard } from "@/components/followups/followups-board";
import { api, NotFoundError } from "@/lib/api/client";
import type { FollowUp } from "@/lib/api/schemas";
import { withAsOf } from "@/lib/asof";
import { parseLineKey } from "@/lib/filters";
import { genericDraft } from "@/lib/line-actions";
import { getT } from "@/lib/i18n/server";
import type { T } from "@/lib/i18n/translate";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { cn } from "@/lib/utils";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("followups.title") };
}

async function composeFor(key: string, asOf: string, drafts: FollowUp[], t: T): Promise<ComposerDraft | null> {
  const existing = drafts.find((d) => d.line.key === key);
  if (existing) return existing;
  try {
    const line = await api.line(asOf, key);
    const language = line.supplier.group === "1901" ? "it" : "en";
    const text = genericDraft(line, language, line.promise.date);
    return {
      trigger_label: t("followups.manual"),
      line,
      language,
      ...text,
      facts: {
        po: line.display,
        line: line.r,
        item: line.item.code,
        qty: line.qty,
        need_date: line.need_date,
        last_promise: line.promise.date,
      },
      thread: line.timeline
        .filter((t) => t.email_id !== null)
        .slice(-5)
        .map((t) => ({
          email_id: t.email_id ?? 0,
          sent_at: t.at,
          direction: t.kind === "email_in" ? "supplier_to_innova" : "innova_to_supplier",
          summary: t.summary ?? t.title,
        })),
    };
  } catch (error) {
    if (error instanceof NotFoundError) return null;
    throw error;
  }
}

export default async function FollowupsPage({ searchParams }: PageProps<"/followups">) {
  await requireAccess("/followups");
  const raw = await searchParams;
  const tab = raw.tab === "sent" ? "sent" : "to_approve";
  const { asOf, today } = await getAsOf();
  const t = await getT();
  // The persisted queue (engine runs) when there is one; otherwise the read-only preview.
  const [queued, queuedSent, preview, sentInData] = await Promise.all([
    api.queue(asOf, "to_approve"),
    api.queue(asOf, "sent"),
    api.followups(asOf, "to_approve"),
    api.followups(asOf, "sent"),
  ]);
  const toApprove = queued.items.length || queuedSent.items.length ? queued : preview;
  const sent = { ...sentInData, items: [...queuedSent.items, ...sentInData.items] };
  const composeKey = parseLineKey({ line: raw.compose });
  const composeDraft = composeKey ? await composeFor(composeKey, asOf, toApprove.items, t) : null;

  const suppliers = new Set(toApprove.items.map((d) => d.line.supplier.account)).size;
  const tabs = [
    { value: "to_approve", label: t("followups.tabToApprove"), count: toApprove.items.length, href: withAsOf("/followups", asOf, today) },
    { value: "sent", label: t("followups.tabSent"), count: sent.items.length, href: withAsOf("/followups?tab=sent", asOf, today) },
  ];
  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <PageIntro
        sentence={
          toApprove.items.length
            ? t("followups.intro", { n: toApprove.items.length, suppliers })
            : t("followups.introNone")
        }
        stats={[{ label: t("followups.sentStat"), value: sent.items.length }]}
      />
      <nav aria-label={t("followups.lists")} className="flex gap-1 border-b">
        {tabs.map((tb) => (
          <Link
            key={tb.value}
            href={tb.href}
            aria-current={tab === tb.value ? "page" : undefined}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm transition-colors",
              tab === tb.value ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {tb.label} <span className="ml-1 font-mono text-xs tabular-nums text-muted-foreground">{tb.count}</span>
          </Link>
        ))}
      </nav>
      {tab === "to_approve" ? (
        <FollowupsBoard key={asOf} initial={toApprove.items} asOf={asOf} composeDraft={composeDraft} />
      ) : sent.items.length ? (
        <div className="flex flex-col gap-3">
          {sent.items.map((d) => (
            <DraftCard key={d.id} draft={d} asOf={asOf} readOnly />
          ))}
        </div>
      ) : (
        <div className="rounded-xl border bg-card shadow-xs">
          <EmptyState title={t("followups.sentEmpty")} />
        </div>
      )}
    </div>
  );
}
