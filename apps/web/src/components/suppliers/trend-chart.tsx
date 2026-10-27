"use client";

import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { formatDay } from "@/lib/dates";

type Point = { week: string; late_rate: number | null; received: number };

function ChartTooltip({ active, payload }: { active?: boolean; payload?: { payload: Point }[] }) {
  if (!active || !payload?.length) return null;
  const p = payload[0].payload;
  return (
    <div className="rounded-md border bg-popover px-2.5 py-1.5 text-xs shadow-sm">
      <div className="text-muted-foreground">Week of {formatDay(p.week)}</div>
      <div className="tabular-nums">
        {p.late_rate === null ? "no receipts" : `${Math.round(p.late_rate * 100)}% late`} · {p.received} received
      </div>
    </div>
  );
}

/** Weekly late rate: one accent line, one faint baseline, direct end label, no gridlines. */
export function TrendChart({ data }: { data: Point[] }) {
  const last = [...data].reverse().find((d) => d.late_rate !== null);
  return (
    <figure className="flex flex-col gap-2">
      <div className="h-36 w-full" role="img" aria-label={`Weekly late rate, last ${data.length} weeks${last ? `; latest ${Math.round((last.late_rate ?? 0) * 100)}%` : ""}`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 40, bottom: 0, left: 0 }}>
            <XAxis
              dataKey="week"
              tickFormatter={(w: string) => formatDay(w)}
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
                    {Math.round((last.late_rate ?? 0) * 100)}%
                  </text>
                ) : (
                  <g key={index} />
                )
              }
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="text-xs text-muted-foreground">Share of lines received more than 7 days after the need date, per week</figcaption>
    </figure>
  );
}
