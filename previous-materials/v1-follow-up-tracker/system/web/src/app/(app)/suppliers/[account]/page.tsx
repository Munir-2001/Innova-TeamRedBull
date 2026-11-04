import { ArrowLeftIcon } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { Panel } from "@/components/data/panel";
import { KpiStrip } from "@/components/data/kpi-tile";
import { StatTile } from "@/components/data/stat-tile";
import { LineSheet } from "@/components/line-detail/line-sheet";
import { LinesTable } from "@/components/lines/lines-table";
import { ReasonsBars } from "@/components/suppliers/reasons-bars";
import { TrendChart } from "@/components/suppliers/trend-chart";
import { api, NotFoundError } from "@/lib/api/client";
import { withAsOf } from "@/lib/asof";
import { formatNumber, formatPercent } from "@/lib/format";
import type { Locale } from "@/lib/i18n/config";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return { title: t("supplier.title") };
}

const pct = (v: number | null, locale: Locale) => (v === null ? "—" : formatPercent(v, locale));
const wd = (v: number | null, unit: string, locale: Locale) =>
  v === null ? "—" : `${formatNumber(v, locale, { minDigits: 1, maxDigits: 1 })} ${unit}`;

export default async function SupplierPage({ params }: PageProps<"/suppliers/[account]">) {
  await requireAccess("/suppliers");
  const t = await getT();
  const unit = t("unit.wd");
  const { account } = await params;
  if (!/^\d{4,10}$/.test(account)) notFound();
  const { asOf, today } = await getAsOf();
  const s = await api.supplier(asOf, account).catch((error: unknown) => {
    if (error instanceof NotFoundError) notFound();
    throw error;
  });
  return (
    <div className="flex flex-col gap-6">
      <Link href={withAsOf("/suppliers", asOf, today)} className="inline-flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeftIcon className="size-3.5" /> {t("supplier.back")}
      </Link>
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 className="text-2xl font-semibold tracking-tight">{s.name ?? s.account}</h2>
        <span className="font-mono text-sm text-muted-foreground">
          {s.account} · {t("supplier.group", { group: s.group })}
        </span>
      </div>
      <KpiStrip className="lg:grid-cols-5 xl:grid-cols-5">
        <StatTile label={t("supplier.openLines")} value={formatNumber(s.open_lines, t.locale)} hint={t("supplier.atRisk", { n: s.at_risk })} />
        <StatTile label={t("supplier.lateRate")} value={pct(s.late_rate, t.locale)} hint={t("supplier.received", { n: s.received_lines })} />
        <StatTile label={t("supplier.medianReply")} value={wd(s.median_reply_wd, unit, t.locale)} />
        <StatTile label={t("supplier.confirmationLag")} value={wd(s.confirmation_lag_wd, unit, t.locale)} />
        <StatTile
          label={t("supplier.promisesKept")}
          value={pct(s.revised_promise_reliability, t.locale)}
          hint={t("supplier.warningLead", { value: wd(s.warning_lead_wd, unit, t.locale) })}
        />
      </KpiStrip>
      <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
        <Panel title={t("supplier.trendTitle")}>
          <div className="p-4">
            <TrendChart data={s.trend} />
          </div>
        </Panel>
        <Panel title={t("supplier.reasonsTitle")}>
          <div className="p-4">
            <ReasonsBars reasons={s.reasons} />
          </div>
        </Panel>
      </div>
      <section className="flex flex-col gap-3">
        <h3 className="text-sm font-medium text-muted-foreground">{t("supplier.openLinesTitle")}</h3>
        <LinesTable lines={s.open_line_items} asOf={asOf} emptyTitle={t("supplier.noOpenLines")} maxHeight="70dvh" />
      </section>
      <LineSheet />
    </div>
  );
}
