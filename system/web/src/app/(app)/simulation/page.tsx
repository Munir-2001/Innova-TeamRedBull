import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { EmptyState } from "@/components/data/empty-state";
import { PageIntro } from "@/components/data/page-intro";
import { SimChart } from "@/components/sim/sim-chart";
import { SimDaysTable } from "@/components/sim/sim-days-table";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api/client";
import { formatDate } from "@/lib/format";
import { getT } from "@/lib/i18n/server";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { shortSimId, statusLabel, totals } from "@/lib/sim";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("sim.title") };
}

/** Simulation mode (#51): the run's range and status, events per day, and the day table. */
export default async function SimulationPage() {
  await requireAccess("/simulation");
  const [t, sim, { sim: clock }] = await Promise.all([getT(), api.sim(), getAsOf()]);
  if (!sim.enabled || !clock) notFound();
  const sum = totals(sim.days);
  const facts = [
    { label: t("sim.runLabel"), value: shortSimId(sim.sim_id) },
    { label: t("sim.range"), value: `${formatDate(sim.start)} → ${formatDate(sim.end)}` },
    { label: t("sim.source"), value: sim.source },
    { label: t("sim.status"), value: `${statusLabel(sim.status, t)} · ${t("sim.progress", { done: sim.days_done, total: sim.days_total })}` },
    { label: t("sim.clock"), value: formatDate(clock.day) },
  ];
  return (
    <div className="flex flex-col gap-5">
      <PageIntro sentence={t("sim.intro")} />
      <Card>
        <CardHeader>
          <CardTitle>{t("sim.runLabel")} {shortSimId(sim.sim_id)}</CardTitle>
          <CardDescription>
            {t("sim.totals", { emails: sum.emails, events: sum.events, high: sum.high, byHand: sum.linkByHand })}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm md:grid-cols-5">
            {facts.map((f) => (
              <div key={f.label} className="flex flex-col gap-0.5">
                <dt className="text-xs text-muted-foreground">{f.label}</dt>
                <dd className="font-medium tabular-nums">{f.value}</dd>
              </div>
            ))}
          </dl>
        </CardContent>
      </Card>
      {sim.days.length ? (
        <>
          <Card>
            <CardHeader>
              <CardTitle>{t("sim.chart")}</CardTitle>
              <CardDescription>{t("sim.chartHint")}</CardDescription>
            </CardHeader>
            <CardContent>
              <SimChart days={sim.days} />
            </CardContent>
          </Card>
          <SimDaysTable days={sim.days} clockDay={clock.day} />
        </>
      ) : (
        <div className="rounded-xl border bg-card shadow-xs">
          <EmptyState title={t("sim.empty")} />
        </div>
      )}
    </div>
  );
}
