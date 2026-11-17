"use client";

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { SimDay } from "@/lib/api/sim";
import { urgencyLabel } from "@/lib/events";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { chartData } from "@/lib/sim";

/** Events per simulated day, stacked by urgency (counts only). */
export function SimChart({ days }: { days: SimDay[] }) {
  const t = useT();
  const data = chartData(days);
  return (
    <div className="h-48 w-full" role="img" aria-label={t("sim.chart")}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis dataKey="day" tickFormatter={(d: string) => formatDate(d).slice(0, 5)} tickLine={false} axisLine={false} fontSize={11} minTickGap={24} />
          <YAxis allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} width={40} />
          <Tooltip labelFormatter={(d) => formatDate(String(d))} cursor={{ fill: "var(--muted)" }} />
          <Bar dataKey="high" stackId="u" name={urgencyLabel("High", t)} fill="var(--late)" />
          <Bar dataKey="medium" stackId="u" name={urgencyLabel("Medium", t)} fill="var(--risk)" />
          <Bar dataKey="low" stackId="u" name={urgencyLabel("Low", t)} fill="var(--chart-2)" />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
