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
import { formatDate } from "@/lib/format";
import { getT } from "@/lib/i18n/server";
import { requireAccess } from "@/lib/session";
import { cn } from "@/lib/utils";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return { title: t("dev.title") };
}

const asOf = FIXTURE_AS_OF;

/** Renders the same content in a forced-light and a forced-dark panel. */
async function Pair({ title, children, stack = false }: { title: string; children: React.ReactNode; stack?: boolean }) {
  const t = await getT();
  return (
    <section className="flex flex-col gap-3" aria-labelledby={`g-${title}`}>
      <h2 id={`g-${title}`} className="text-sm font-medium text-muted-foreground">
        {title}
      </h2>
      <div className={cn("grid gap-3", stack ? "grid-cols-1" : "xl:grid-cols-2")}>
        {(["light", "dark"] as const).map((theme) => (
          <div key={theme} className={cn(theme, "rounded-xl border bg-background p-5 text-foreground")}>
            <div className="mb-3 text-xs text-muted-foreground uppercase">{t(theme === "light" ? "dev.light" : "dev.dark")}</div>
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
  const t = await getT();
  return (
    <div className="flex flex-col gap-10">
      <PageIntro sentence={t("dev.intro")} stats={[{ label: t("dev.asOf"), value: formatDate(asOf) }]} />

      <Pair title={t("dev.s.shell")}>
        <div className="flex flex-col gap-3">
          <ReplayBanner asOf={asOf} backHref="/dev/ui" />
          <div className="flex items-center gap-3">
            <AsOfPicker />
            <ThemeToggle />
          </div>
        </div>
      </Pair>

      <Pair title={t("dev.s.state")}>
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

      <Pair title={t("dev.s.dates")}>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
          <dt className="text-muted-foreground">{t("dev.future")}</dt>
          <dd><RelDate date="2025-07-03" asOf={asOf} /></dd>
          <dt className="text-muted-foreground">{t("dev.pastEmphasis")}</dt>
          <dd><RelDate date="2025-06-24" asOf={asOf} emphasis /></dd>
          <dt className="text-muted-foreground">{t("dev.oldPromise")}</dt>
          <dd><RelDate date="2025-06-26" asOf={asOf} previous="2025-06-19" /></dd>
          <dt className="text-muted-foreground">{t("dev.gap")}</dt>
          <dd className="flex gap-4"><GapBadge gapWd={-2} /><GapBadge gapWd={2} /><GapBadge gapWd={9} /><GapBadge gapWd={null} /></dd>
          <dt className="text-muted-foreground">{t("dev.risk")}</dt>
          <dd className="flex gap-6"><RiskBar score={22} /><RiskBar score={55} /><RiskBar score={86} reason={t("dev.riskReason")} /><RiskBar score={null} /></dd>
          <dt className="text-muted-foreground">{t("dev.rate")}</dt>
          <dd><RateBar value={0.22} tone="risk" label={t("dev.lateRate")} /></dd>
        </dl>
      </Pair>

      <Pair title={t("dev.s.kpi")} stack>
        <KpiStrip>
          <KpiTile label={t("dev.kpi.toApprove")} kpi={FIXTURE_KPIS.to_approve} />
          <KpiTile label={t("dev.kpi.waitingSupplier")} kpi={FIXTURE_KPIS.waiting_on_supplier} />
          <KpiTile label={t("dev.kpi.waitingUs")} kpi={FIXTURE_KPIS.waiting_on_us} />
          <KpiTile label={t("dev.kpi.atRisk")} kpi={FIXTURE_KPIS.at_risk} />
        </KpiStrip>
      </Pair>

      <Pair title={t("dev.s.table")} stack>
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

      <Pair title={t("dev.s.timeline")}>
        <TimelineFeed entries={FIXTURE_LINE_DETAIL.timeline} asOf={asOf} />
      </Pair>

      <Pair title={t("dev.s.drafts")}>
        <GalleryDrafts drafts={FIXTURE_FOLLOWUPS} asOf={asOf} />
      </Pair>

      <Pair title={t("dev.s.reasons")}>
        <ReasonsBars reasons={[{ category: "material_shortage", count: 9 }, { category: "logistics_transport", count: 5 }, { category: "production_capacity", count: 3 }, { category: "none_stated", count: 2 }]} />
      </Pair>

      <Pair title={t("dev.s.empty")}>
        <div className="flex flex-col gap-4">
          <div className="rounded-xl border bg-card shadow-xs">
            <EmptyState title={t("dev.emptyTitle")} description={t("dev.emptyHint")} />
          </div>
          <KpiTilesSkeleton />
          <TableSkeleton rows={3} columns={5} />
        </div>
      </Pair>

      <Pair title={t("dev.s.actions")}>
        <GalleryActions />
      </Pair>

      <Pair title={t("dev.s.detail")} stack>
        <LineDetailView line={FIXTURE_LINE_DETAIL} asOf={asOf} />
      </Pair>
    </div>
  );
}
