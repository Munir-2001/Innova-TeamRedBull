"use client";

import { Line, LineChart, YAxis } from "recharts";

import { useReducedMotion } from "@/lib/use-reduced-motion";

/** 80×24, no axes. Accent colour; the last point is emphasised. The line draws itself in. */
export function Sparkline({ data, width = 80, height = 24, label }: { data: number[]; width?: number; height?: number; label: string }) {
  const reduced = useReducedMotion();
  const points = data.map((value, index) => ({ index, value }));
  const min = Math.min(...data);
  const max = Math.max(...data);
  return (
    <div role="img" aria-label={label} style={{ width, height }}>
      <LineChart width={width} height={height} data={points} margin={{ top: 3, right: 3, bottom: 3, left: 3 }}>
        <YAxis hide domain={[min === max ? min - 1 : min, max]} />
        <Line
          type="monotone"
          dataKey="value"
          stroke="var(--primary)"
          strokeWidth={1.25}
          isAnimationActive={!reduced}
          animationDuration={700}
          animationEasing="ease-out"
          dot={(props: { cx?: number; cy?: number; index?: number }) =>
            props.index === points.length - 1 ? (
              <circle key="last" cx={props.cx} cy={props.cy} r={2} fill="var(--primary)" />
            ) : (
              <g key={props.index} />
            )
          }
        />
      </LineChart>
    </div>
  );
}
