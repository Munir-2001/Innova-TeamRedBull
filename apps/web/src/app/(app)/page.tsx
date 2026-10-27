import type { Metadata } from "next";

import { KpiStrip, KpiTile } from "@/components/data/kpi-tile";
import { Panel } from "@/components/data/panel";
import { ApproveNow } from "@/components/today/approve-now";
import { LineList } from "@/components/today/line-list";
import { api } from "@/lib/api/client";
import { getToday } from "@/lib/api/cached";
import { withAsOf } from "@/lib/asof";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export const metadata: Metadata = { title: "Today" };

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export default async function TodayPage() {
  await requireAccess("/");
  const { asOf, today } = await getAsOf();
  const [data, queued] = await Promise.all([getToday(asOf), api.queue(asOf, "to_approve")]);
  // Actionable drafts from the persisted queue when the engine has run; else the preview.
  const approveNow = queued.items.length ? queued.items.slice(0, 5) : data.approve_now;
  const k = data.kpis;
  const link = (href: string) => withAsOf(href, asOf, today);

  return (
    <div className="flex flex-col gap-8">
      <p className="max-w-4xl text-2xl leading-snug font-medium tracking-tight text-balance">
        <span className="text-muted-foreground">
          {data.greeting.weekday} {data.greeting.date} ·{" "}
        </span>
        {plural(k.to_approve.value, "follow-up", "follow-ups")} to approve,{" "}
        {plural(data.suppliers_waiting_on_us, "supplier", "suppliers")} waiting on us,{" "}
        {plural(k.at_risk.value, "line", "lines")} at risk in the next 10 working days.
      </p>

      <KpiStrip>
        <KpiTile label="To approve" kpi={k.to_approve} href={link("/followups")} />
        <KpiTile label="Waiting on supplier" kpi={k.waiting_on_supplier} href={link("/orders?scope=open")} />
        <KpiTile label="Waiting on us" kpi={k.waiting_on_us} href={link("/inbox")} />
        <KpiTile label="At risk · next 10 wd" kpi={k.at_risk} href={link("/orders")} tone="late" />
      </KpiStrip>

      <div className="grid gap-6 lg:grid-cols-2">
        <Panel title="Approve now" action={{ label: "All follow-ups", href: link("/followups") }}>
          <ApproveNow key={asOf} drafts={approveNow} />
        </Panel>
        <Panel title="At risk this week" action={{ label: "Orders at risk", href: link("/orders?horizon=5") }}>
          <LineList lines={data.at_risk_week} asOf={asOf} today={today} empty="Nothing at risk this week" />
        </Panel>
      </div>

      <Panel title="Waiting on supplier, oldest first" action={{ label: "All open lines", href: link("/orders?scope=open") }}>
        <LineList lines={data.waiting_on_supplier} asOf={asOf} today={today} empty="No supplier owes us an answer" waiting />
      </Panel>
    </div>
  );
}
