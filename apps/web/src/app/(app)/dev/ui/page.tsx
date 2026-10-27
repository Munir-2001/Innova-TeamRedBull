import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { EmptyState } from "@/components/data/empty-state";
import { GapBadge } from "@/components/data/gap-badge";
import { KpiStrip, KpiTile } from "@/components/data/kpi-tile";
import { PageIntro } from "@/components/data/page-intro";
import { RateBar } from "@/components/data/rate-bar";
import { RelDate } from "@/components/data/rel-date";
import { RiskBar } from "@/components/data/risk-bar";
import { KpiTilesSkeleton, TableSkeleton } from "@/components/data/skeletons";
import { StatePill, ToneDot } from "@/components/data/state";
import { GalleryActions, GalleryDrafts, GalleryTable } from "@/components/dev/gallery-client";
import { LineDetailView } from "@/components/line-detail/line-detail-view";
import { PromiseChart } from "@/components/line-detail/promise-chart";
import { TimelineFeed } from "@/components/line-detail/timeline-feed";
import { AsOfPicker } from "@/components/shell/as-of-picker";
import { ReplayBanner } from "@/components/shell/replay-banner";
import { ThemeToggle } from "@/components/shell/theme-toggle";
import { ReasonsBars } from "@/components/suppliers/reasons-bars";
import { STATES } from "@/lib/api/schemas";
import {
  FIXTURE_AS_OF,
  FIXTURE_FOLLOWUPS,
  FIXTURE_KPIS,
  FIXTURE_LINE_DETAIL,
  FIXTURE_LINES,
} from "@/lib/fixtures";
import { requireAccess } from "@/lib/session";
import { cn } from "@/lib/utils";

export const metadata: Metadata = { title: "Components" };

const asOf = FIXTURE_AS_OF;

/** Renders the same content in a forced-light and a forced-dark panel. */
function Pair({ title, children, stack = false }: { title: string; children: React.ReactNode; stack?: boolean }) {
  return (
    <section className="flex flex-col gap-3" aria-labelledby={`g-${title}`}>
      <h2 id={`g-${title}`} className="text-sm font-medium text-muted-foreground">
        {title}
      </h2>
      <div className={cn("grid gap-3", stack ? "grid-cols-1" : "xl:grid-cols-2")}>
        {(["light", "dark"] as const).map((theme) => (
          <div key={theme} className={cn(theme, "rounded-xl border bg-background p-5 text-foreground")}>
            <div className="mb-3 text-xs text-muted-foreground uppercase">{theme}</div>
            {children}
          </div>
        ))}
      </div>
    </section>
  );
}

export default async function DevUiPage() {
  await requireAccess("/dev/ui");
  if (process.env.NODE_ENV === "production" && process.env.ENABLE_DEV_UI !== "1") notFound();
  return (
    <div className="flex flex-col gap-10">
      <PageIntro sentence="Component gallery — synthetic fixtures, light and dark." stats={[{ label: "as of", value: asOf }]} />

      <Pair title="Shell: ReplayBanner, AsOfPicker, ThemeToggle">
        <div className="flex flex-col gap-3">
          <ReplayBanner asOf={asOf} backHref="/dev/ui" />
          <div className="flex items-center gap-3">
            <AsOfPicker />
            <ThemeToggle />
          </div>
        </div>
      </Pair>

      <Pair title="StatePill · StateDot · tones">
        <div className="flex flex-wrap gap-2">
          {STATES.map((s) => (
            <StatePill key={s} state={s} />
          ))}
        </div>
        <div className="mt-3 flex items-center gap-3">
          {(["ok", "risk", "late", "wait", "idle"] as const).map((t) => (
            <span key={t} className="inline-flex items-center gap-1.5 text-sm">
              <ToneDot tone={t} /> {t}
            </span>
          ))}
        </div>
      </Pair>

      <Pair title="RelDate · GapBadge · RiskBar · RateBar">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
          <dt className="text-muted-foreground">Future</dt>
          <dd><RelDate date="2025-07-03" asOf={asOf} /></dd>
          <dt className="text-muted-foreground">Past (emphasis)</dt>
          <dd><RelDate date="2025-06-24" asOf={asOf} emphasis /></dd>
          <dt className="text-muted-foreground">With old promise (hover)</dt>
          <dd><RelDate date="2025-06-26" asOf={asOf} previous="2025-06-19" /></dd>
          <dt className="text-muted-foreground">Gap</dt>
          <dd className="flex gap-4"><GapBadge gapWd={-2} /><GapBadge gapWd={2} /><GapBadge gapWd={9} /><GapBadge gapWd={null} /></dd>
          <dt className="text-muted-foreground">Risk</dt>
          <dd className="flex gap-6"><RiskBar score={22} /><RiskBar score={55} /><RiskBar score={86} reason="Overdue, no news" /><RiskBar score={null} /></dd>
          <dt className="text-muted-foreground">Rate</dt>
          <dd><RateBar value={0.22} tone="risk" label="Late rate" /></dd>
        </dl>
      </Pair>

      <Pair title="KpiTile + Sparkline" stack>
        <KpiStrip>
          <KpiTile label="To approve" kpi={FIXTURE_KPIS.to_approve} />
          <KpiTile label="Waiting on supplier" kpi={FIXTURE_KPIS.waiting_on_supplier} />
          <KpiTile label="Waiting on us" kpi={FIXTURE_KPIS.waiting_on_us} />
          <KpiTile label="At risk · next 10 wd" kpi={FIXTURE_KPIS.at_risk} />
        </KpiStrip>
      </Pair>

      <Pair title="DataTable (lines): sort, columns, j/k/enter, stripes, hover actions" stack>
        <GalleryTable lines={FIXTURE_LINES} asOf={asOf} />
      </Pair>

      <Pair title="PromiseChart">
        <PromiseChart
          orderDate={FIXTURE_LINE_DETAIL.d_order}
          needDate={FIXTURE_LINE_DETAIL.need_date}
          asOf={asOf}
          receivedOn={null}
          promises={FIXTURE_LINE_DETAIL.promises}
        />
      </Pair>

      <Pair title="TimelineFeed">
        <TimelineFeed entries={FIXTURE_LINE_DETAIL.timeline} asOf={asOf} />
      </Pair>

      <Pair title="DraftCard + Composer (Edit opens it)">
        <GalleryDrafts drafts={FIXTURE_FOLLOWUPS} asOf={asOf} />
      </Pair>

      <Pair title="Reasons mix">
        <ReasonsBars reasons={[{ category: "material_shortage", count: 9 }, { category: "logistics_transport", count: 5 }, { category: "production_capacity", count: 3 }, { category: "none_stated", count: 2 }]} />
      </Pair>

      <Pair title="EmptyState · Skeletons">
        <div className="flex flex-col gap-4">
          <div className="rounded-xl border bg-card shadow-xs">
            <EmptyState title="Nothing at risk in the next 10 working days" description="Change the horizon or filters to see more lines." />
          </div>
          <KpiTilesSkeleton />
          <TableSkeleton rows={3} columns={5} />
        </div>
      </Pair>

      <Pair title="Buttons · CommandPalette · Toast with undo">
        <GalleryActions />
      </Pair>

      <Pair title="PO line detail (sheet content)" stack>
        <LineDetailView line={FIXTURE_LINE_DETAIL} asOf={asOf} />
      </Pair>
    </div>
  );
}
