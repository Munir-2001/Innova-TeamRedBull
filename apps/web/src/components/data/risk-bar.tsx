"use client";

import { useT } from "@/lib/i18n/client";
import { riskTone, TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

import { TickField } from "./tick-field";

/** Score 0–100 as a hairline tick field plus the number; "no score" when the model has none. */
export function RiskBar({ score, reason, className }: { score: number | null; reason?: string | null; className?: string }) {
  const t = useT();
  if (score === null) {
    return (
      <div className={cn("flex min-w-0 flex-col gap-0.5", className)}>
        <span className="text-xs text-muted-foreground">{t("risk.noScore")}</span>
        {reason ? <span className="truncate text-xs text-muted-foreground">{reason}</span> : null}
      </div>
    );
  }
  const value = Math.max(0, Math.min(100, Math.round(score)));
  const tone = riskTone(value);
  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      <div className="flex items-center gap-2">
        <TickField value={value} fillClass={TONE_CLASS[tone].bar} label={t("risk.score")} />
        <span className={cn("font-mono text-xs font-medium tabular-nums", TONE_CLASS[tone].text)}>{value}</span>
      </div>
      {reason ? <span className="truncate text-xs text-muted-foreground">{reason}</span> : null}
    </div>
  );
}
