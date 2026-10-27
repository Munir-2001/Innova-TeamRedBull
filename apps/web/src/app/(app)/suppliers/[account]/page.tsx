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
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export const metadata: Metadata = { title: "Supplier" };

const pct = (v: number | null) => (v === null ? "—" : `${Math.round(v * 100)}%`);
const wd = (v: number | null) => (v === null ? "—" : `${v.toFixed(1)} wd`);

export default async function SupplierPage({ params }: PageProps<"/suppliers/[account]">) {
  await requireAccess("/suppliers");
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
        <ArrowLeftIcon className="size-3.5" /> Suppliers
      </Link>
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 className="text-2xl font-semibold tracking-tight">{s.name ?? s.account}</h2>
        <span className="font-mono text-sm text-muted-foreground">
          {s.account} · group {s.group}
        </span>
      </div>
      <KpiStrip className="lg:grid-cols-5 xl:grid-cols-5">
        <StatTile label="Open lines" value={s.open_lines} hint={`${s.at_risk} at risk`} />
        <StatTile label="Late rate" value={pct(s.late_rate)} hint={`${s.received_lines} received`} />
        <StatTile label="Median reply" value={wd(s.median_reply_wd)} />
        <StatTile label="Confirmation lag" value={wd(s.confirmation_lag_wd)} />
        <StatTile label="Revised promises kept" value={pct(s.revised_promise_reliability)} hint={`warning lead ${wd(s.warning_lead_wd)}`} />
      </KpiStrip>
      <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
        <Panel title="Late rate, last 12 weeks">
          <div className="p-4">
            <TrendChart data={s.trend} />
          </div>
        </Panel>
        <Panel title="Delay reasons">
          <div className="p-4">
            <ReasonsBars reasons={s.reasons} />
          </div>
        </Panel>
      </div>
      <section className="flex flex-col gap-3">
        <h3 className="text-sm font-medium text-muted-foreground">Open lines</h3>
        <LinesTable lines={s.open_line_items} asOf={asOf} emptyTitle="No open lines" maxHeight="70dvh" />
      </section>
      <LineSheet />
    </div>
  );
}
