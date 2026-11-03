"use client";

import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { formatDate, formatNumber, formatPercent } from "@/lib/format";
import { useT } from "@/lib/i18n/client";

type Point = { week: string; late_rate: number | null; received: number };

function ChartTooltip({ active, payload }: { active?: boolean; payload?: { payload: Point }[] }) {
  const t = useT();
  if (!active || !payload?.length) return null;
  const p = payload[0].payload;
  return (
    <div className="rounded-md border bg-popover px-2.5 py-1.5 text-xs shadow-sm">
      <div className="text-muted-foreground">{t("suppliers.trend.weekOf", { date: formatDate(p.week) })}</div>
      <div className="tabular-nums">
        {p.late_rate === null ? t("suppliers.trend.noReceipts") : t("suppliers.trend.late", { pct: formatPercent(p.late_rate, t.locale) })} ·{" "}
        {t("suppliers.trend.received", { n: formatNumber(p.received, t.locale) })}
      </div>
    </div>
  );
}

/** Weekly late rate: one accent line, one faint baseline, direct end label, no gridlines. */
export function TrendChart({ data }: { data: Point[] }) {
  const t = useT();
  const last = [...data].reverse().find((d) => d.late_rate !== null);
  return (
    <figure className="flex flex-col gap-2">
      <div className="h-36 w-full" role="img" aria-label={`${t("suppliers.trend.aria", { n: data.length })}${last ? t("suppliers.trend.ariaLatest", { pct: formatPercent(last.late_rate ?? 0, t.locale) }) : ""}`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 40, bottom: 0, left: 0 }}>
            <XAxis
              dataKey="week"
              tickFormatter={(w: string) => formatDate(w).slice(0, 5)}
              tick={{ fontSize: 12, fill: "var(--muted-foreground)" }}
              axisLine={{ stroke: "var(--border)" }}
              tickLine={false}
              interval="preserveStartEnd"
              minTickGap={40}
            />
            <YAxis hide domain={[0, 1]} />
            <Tooltip content={<ChartTooltip />} cursor={{ stroke: "var(--border)" }} />
            <Line
              type="monotone"
              dataKey="late_rate"
              stroke="var(--primary)"
              strokeWidth={1.75}
              dot={false}
              connectNulls
              isAnimationActive={false}
              label={({ x, y, index }: { x?: number | string; y?: number | string; index?: number }) =>
                index === data.length - 1 && last ? (
                  <text key="end" x={Number(x ?? 0) + 6} y={Number(y ?? 0) + 4} fontSize={12} fill="var(--primary)">
                    {formatPercent(last.late_rate ?? 0, t.locale)}
                  </text>
                ) : (
                  <g key={index} />
                )
              }
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="text-xs text-muted-foreground">{t("suppliers.trend.caption")}</figcaption>
    </figure>
  );
}
