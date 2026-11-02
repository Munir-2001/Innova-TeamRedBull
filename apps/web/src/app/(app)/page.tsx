import { CalendarOffIcon, InboxIcon } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { EmptyState } from "@/components/data/empty-state";
import { PageIntro } from "@/components/data/page-intro";
import { TodayList } from "@/components/events/today-list";
import { FilterChips, type ChipDef } from "@/components/table/filter-chips";
import { AgentError, api } from "@/lib/api/client";
import { URGENCIES } from "@/lib/api/events";
import { withAsOf } from "@/lib/asof";
import { formatGreetingDate, formatLongDay } from "@/lib/dates";
import { filterByUrgency, MODE_LABEL, parseTodayFilters } from "@/lib/events";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export const metadata: Metadata = { title: "Today" };

const CHIPS: ChipDef[] = [
  {
    kind: "segmented",
    param: "source",
    label: "Source",
    defaultValue: "all",
    options: [
      { value: "all", label: "All" },
      { value: "announced", label: "Announced" },
      { value: "predicted", label: "Predicted" },
    ],
  },
  {
    kind: "segmented",
    param: "mode",
    label: "Arrival mode",
    defaultValue: "announced",
    options: [
      { value: "announced", label: MODE_LABEL.announced },
      { value: "with_slip", label: MODE_LABEL.with_slip },
    ],
  },
  { kind: "multi", param: "urgency", label: "Urgency", options: URGENCIES.map((u) => ({ value: u, label: u })) },
];

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export default async function TodayPage({ searchParams }: PageProps<"/">) {
  await requireAccess("/");
  const { asOf, today } = await getAsOf();
  const filters = parseTodayFilters(await searchParams);
  const greeting = formatGreetingDate(asOf);

  const meta = await api.eventsMeta().catch((error: unknown) => {
    if (error instanceof AgentError && error.status === 503) return null;
    throw error;
  });
  if (!meta) {
    return <EmptyState icon={<CalendarOffIcon className="size-4" />} title="Impact data unavailable" description="The contract package is missing or invalid on the agent. Ask for a new export." />;
  }
  if (asOf > meta.export_date) {
    return (
      <EmptyState
        icon={<CalendarOffIcon className="size-4" />}
        title={`The data ends on ${formatLongDay(meta.export_date)}`}
        description="Nothing is known after the export date. Replay an earlier day to see its delays."
        className="gap-3"
      >
        <Link href={withAsOf("/", meta.export_date, today)} className="text-sm font-medium underline underline-offset-4">
          View {formatLongDay(meta.export_date)}
        </Link>
      </EmptyState>
    );
  }

  const data = await api.events(asOf, filters.mode, filters.source);
  const items = filterByUrgency(data.items, filters.urgency);
  const s = data.summary;
  const total = s.announced + s.predicted;

  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        sentence={
          <>
            <span className="text-muted-foreground">
              {greeting.weekday} {greeting.date} ·{" "}
            </span>
            {plural(s.announced, "delay announced", "delays announced")}, {plural(s.predicted, "line", "lines")} predicted late
            <span className="text-muted-foreground"> (our estimate)</span>.
          </>
        }
        stats={[
          { label: "Announced", value: s.announced },
          { label: "Predicted", value: s.predicted },
          { label: "High", value: s.by_urgency.High ?? 0, tone: "late" },
          { label: "Medium", value: s.by_urgency.Medium ?? 0, tone: "risk" },
          { label: "Low", value: s.by_urgency.Low ?? 0 },
          { label: "Link by hand", value: s.link_by_hand, tone: s.link_by_hand ? "risk" : undefined },
        ]}
      />

      <section aria-label="Today's items" className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-2.5">
          <FilterChips chips={CHIPS} />
          <span className="text-xs text-muted-foreground max-md:hidden">
            Ranked by urgency, worst margin, priority · <kbd className="font-mono">j</kbd>/<kbd className="font-mono">k</kbd> move,{" "}
            <kbd className="font-mono">Enter</kbd> opens
          </span>
        </div>
        {items.length ? (
          <TodayList items={items} mode={filters.mode} asOf={asOf} />
        ) : (
          <EmptyState
            icon={<InboxIcon className="size-4" />}
            title={total ? "No items match these filters" : "Nothing announced or predicted late on this day"}
            description={total ? undefined : "No supplier announced a delay and no open PO line is on the predicted-late list."}
          />
        )}
      </section>
    </div>
  );
}
