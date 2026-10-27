import Link from "next/link";

import { EmptyState } from "@/components/data/empty-state";
import { GapBadge } from "@/components/data/gap-badge";
import { RelDate } from "@/components/data/rel-date";
import { StateDot } from "@/components/data/state";
import type { LineRow } from "@/lib/api/schemas";
import { withAsOf } from "@/lib/asof";
import { relativeWd } from "@/lib/dates";

/** Compact line list for Today: opens the PO line sheet on the Orders screen. */
export function LineList({
  lines,
  asOf,
  today,
  empty,
  waiting = false,
}: {
  lines: (LineRow & { waiting_wd?: number })[];
  asOf: string;
  today: string;
  empty: string;
  waiting?: boolean;
}) {
  if (!lines.length) return <EmptyState title={empty} className="py-10" />;
  return (
    <ul className="@container flex flex-col">
      {lines.map((l) => (
        <li key={l.key}>
          <Link
            href={withAsOf(`/orders?scope=open&line=${l.key}`, asOf, today)}
            className="grid grid-cols-[auto_7rem_minmax(0,1fr)_auto_auto] items-center gap-3 border-b px-4 py-2.5 text-sm transition-colors last:border-b-0 hover:bg-muted/60 @max-[34rem]:grid-cols-[auto_7rem_minmax(0,1fr)_auto] @max-[24rem]:grid-cols-[auto_minmax(0,1fr)_auto] @max-[24rem]:gap-y-0.5"
          >
            <StateDot state={l.state} />
            <span className="font-mono">{l.display}</span>
            <span className="min-w-0 truncate text-muted-foreground @max-[34rem]:hidden">
              {l.supplier.name ?? l.supplier.account} · <span className="font-mono">{l.item.code}</span>
            </span>
            {waiting ? (
              <span className="text-right text-muted-foreground tabular-nums whitespace-nowrap @max-[24rem]:col-start-2 @max-[24rem]:row-start-2 @max-[24rem]:text-left">
                waiting {relativeWd(-(l.waiting_wd ?? 0)).replace(" ago", "")}
              </span>
            ) : (
              <RelDate
                date={l.need_date}
                asOf={asOf}
                emphasis
                className="justify-end @max-[24rem]:col-start-2 @max-[24rem]:row-start-2 @max-[24rem]:justify-start"
              />
            )}
            <GapBadge gapWd={l.gap_wd} className="w-16 text-right @max-[24rem]:col-start-3 @max-[24rem]:row-start-1" />
          </Link>
        </li>
      ))}
    </ul>
  );
}
