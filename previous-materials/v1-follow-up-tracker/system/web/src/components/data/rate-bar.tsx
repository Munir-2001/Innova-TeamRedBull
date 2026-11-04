import { TONE_CLASS, type Tone } from "@/lib/state";
import { cn } from "@/lib/utils";

import { TickField } from "./tick-field";

/** Share 0–1 as a hairline tick field with the percentage. */
export function RateBar({ value, tone = "wait", className, label }: { value: number | null; tone?: Tone; className?: string; label: string }) {
  if (value === null) return <span className="text-muted-foreground">—</span>;
  const pct = Math.round(value * 100);
  return (
    <span className={cn("inline-flex items-center justify-end gap-2", className)}>
      <TickField value={pct} fillClass={TONE_CLASS[tone].bar} label={label} />
      <span className="w-9 text-right font-mono text-sm tabular-nums">{pct}%</span>
    </span>
  );
}

export function lateTone(rate: number | null): Tone {
  if (rate === null) return "idle";
  if (rate >= 0.3) return "late";
  return rate >= 0.15 ? "risk" : "ok";
}
