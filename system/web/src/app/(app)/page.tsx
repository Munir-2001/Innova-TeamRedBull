import { CalendarOffIcon, InboxIcon } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";

import { EmptyState } from "@/components/data/empty-state";
import { PageIntro } from "@/components/data/page-intro";
import { DemoPanel } from "@/components/events/demo-panel";
import { TodayCounters } from "@/components/events/today-counters";
import { ExportMenu } from "@/components/events/export-menu";
import { TodayList } from "@/components/events/today-list";
import { FilterChips, type ChipDef } from "@/components/table/filter-chips";
import { AgentError, api } from "@/lib/api/client";
import { PLANNER_GROUPS, type DemoCasesResponse } from "@/lib/api/events";
import { withAsOf } from "@/lib/asof";
import { formatDate, formatGreetingDate } from "@/lib/format";
import { canResetDemo, demoTodayHref, inWindow, isDemoParam, replayWindow } from "@/lib/demo";
import { filterToday, GROUP_TONE, lastCompleteDay, modeLabel, parseTodayFilters, plannerGroupLabel, sourceLabel, urgencyLabel } from "@/lib/events";
import { getT } from "@/lib/i18n/server";
import type { T } from "@/lib/i18n/translate";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("today.title") };
}

function chips(t: T): ChipDef[] {
  return [
    {
      kind: "segmented",
      param: "source",
      label: t("today.source"),
      showLabel: true,
      defaultValue: "all",
      options: [
        { value: "all", label: t("common.all") },
        { value: "announced", label: sourceLabel("announced", t) },
        { value: "predicted", label: sourceLabel("predicted", t) },
      ],
    },
    {
      kind: "segmented",
      param: "mode",
      label: t("today.arrivalMode"),
      showLabel: true,
      defaultValue: "announced",
      options: [
        { value: "announced", label: modeLabel("announced", t) },
        { value: "with_slip", label: modeLabel("with_slip", t) },
      ],
    },
  ];
}

export default async function TodayPage({ searchParams }: PageProps<"/">) {
  const user = await requireAccess("/");
  const { asOf, today } = await getAsOf();
  const raw = await searchParams;
  const filters = parseTodayFilters(raw);
  const t = await getT();
  const greeting = formatGreetingDate(asOf, t.locale);

  const meta = await api.eventsMeta().catch((error: unknown) => {
    if (error instanceof AgentError && error.status === 503) return null;
    throw error;
  });
  if (!meta) {
    return <EmptyState icon={<CalendarOffIcon className="size-4" />} title={t("today.unavailable")} description={t("today.unavailableHint")} />;
  }

  // Demo mode: ?demo=1 on a synthetic package, or a real one with DEMO_REAL_DATA=true (agent env);
  // the replay day stays inside the window.
  const replayDays = replayWindow(meta.export_date, today);
  const demo = isDemoParam(raw) && meta.demo_available && replayDays !== null;
  let demoCases: DemoCasesResponse | null = null;
  if (demo) {
    demoCases = await api.demoCases().catch((error: unknown) => {
      if (error instanceof AgentError) return null;
      throw error;
    });
    if (!inWindow(asOf, replayDays)) redirect(demoTodayHref(demoCases?.anchor ?? replayDays.end));
  }

  if (asOf > meta.export_date) {
    return (
      <EmptyState
        icon={<CalendarOffIcon className="size-4" />}
        title={t("today.dataEnds", { date: formatDate(meta.export_date) })}
        description={t("today.dataEndsHint")}
        className="gap-3"
      >
        <Link href={withAsOf("/", meta.export_date, today)} className="text-sm font-medium underline underline-offset-4">
          {t("today.view", { date: formatDate(meta.export_date) })}
        </Link>
        {meta.demo_available && replayDays ? (
          <Link href="/?demo=1" className="text-sm font-medium underline underline-offset-4">
            {t("today.startDemo")}
          </Link>
        ) : null}
      </EmptyState>
    );
  }

  const data = await api.events(asOf, filters.mode, filters.source);
  const items = filterToday(data.items, filters);
  const s = data.summary;
  const total = s.announced + s.predicted;
  const lastComplete = lastCompleteDay(total, asOf, meta.last_complete_day);

  return (
    <div className="flex flex-col gap-5">
      {demo ? (
        <DemoPanel
          asOf={asOf}
          window={replayDays}
          cases={demoCases?.cases ?? []}
          missing={demoCases?.missing ?? []}
          realData={!meta.synthetic}
          canReset={canResetDemo(user)}
          exitHref={withAsOf("/", asOf, today)}
        />
      ) : null}
      <PageIntro
        sentence={
          <>
            <span className="text-muted-foreground">
              {greeting.weekday} {greeting.date} ·{" "}
            </span>
            {t.n("today.announced", s.announced)}, {t.n("today.predicted", s.predicted)} {t("today.predictedLate")}
            <span className="text-muted-foreground"> {t("today.ourEstimate")}</span>.
          </>
        }
      />
      {data.scope ? (
        <p className="-mt-3 text-sm text-muted-foreground" data-testid="scope-note">
          {data.scope.suppliers + data.scope.buyer_codes > 0
            ? t("today.scoped", { suppliers: data.scope.suppliers, codes: data.scope.buyer_codes })
            : t("today.scopedNone")}
        </p>
      ) : null}
      <TodayCounters
        groups={
          s.by_group
            ? PLANNER_GROUPS.map((g) => ({
                counter: { param: "group", value: g } as const,
                label: plannerGroupLabel(g, t),
                value: s.by_group?.[g] ?? 0,
                tone: GROUP_TONE[g],
              }))
            : []
        }
        counters={[
          { counter: { param: "source", value: "announced" }, label: sourceLabel("announced", t), value: s.announced },
          { counter: { param: "source", value: "predicted" }, label: sourceLabel("predicted", t), value: s.predicted },
          { counter: { param: "urgency", value: "High" }, label: urgencyLabel("High", t), value: s.by_urgency.High ?? 0, tone: "late" },
          { counter: { param: "urgency", value: "Medium" }, label: urgencyLabel("Medium", t), value: s.by_urgency.Medium ?? 0, tone: "risk" },
          { counter: { param: "urgency", value: "Low" }, label: urgencyLabel("Low", t), value: s.by_urgency.Low ?? 0 },
          {
            counter: { param: "link", value: "hand" },
            label: t("today.statLinkByHand"),
            value: s.link_by_hand,
            tone: s.link_by_hand ? "risk" : undefined,
          },
        ]}
      />

      <section aria-label={t("today.items")} className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <FilterChips chips={chips(t)} />
            <ExportMenu asOf={asOf} today={today} mode={filters.mode} source={filters.source} urgency={filters.urgency} />
          </div>
          {meta.demo_available && !demo && replayDays ? (
            <Link href={`/?demo=1&as_of=${inWindow(asOf, replayDays) ? asOf : replayDays.end}`} className="text-xs font-medium underline underline-offset-4">
              {t("today.demoMode")}
            </Link>
          ) : null}
          <span className="text-xs text-muted-foreground max-md:hidden">
            {t("today.ranked")} · <kbd className="font-mono">j</kbd>/<kbd className="font-mono">k</kbd> {t("today.keys")}{" "}
            <kbd className="font-mono">Enter</kbd> {t("today.opens")}
          </span>
        </div>
        {items.length ? (
          <TodayList items={items} mode={filters.mode} source={filters.source} filtered={filters.urgency.length > 0 || filters.linkByHand || filters.group !== "all"} />
        ) : (
          <EmptyState
            icon={<InboxIcon className="size-4" />}
            title={total ? t("today.noMatch") : t("today.nothing")}
            description={total ? undefined : t("today.nothingHint")}
            className="gap-3"
          >
            {lastComplete ? (
              <Link href={withAsOf("/", lastComplete, today)} className="text-sm font-medium underline underline-offset-4">
                {t("today.view", { date: formatDate(lastComplete) })}
              </Link>
            ) : null}
          </EmptyState>
        )}
      </section>
    </div>
  );
}
