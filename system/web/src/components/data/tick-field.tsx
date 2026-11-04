"use client";

import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/** A 0–100 value as a slim rounded meter; the fill takes the tone class. */
export function TickField({
  value,
  fillClass,
  label,
  className,
}: {
  value: number;
  fillClass: string;
  label: string;
  className?: string;
}) {
  const t = useT();
  const pct = Number.isFinite(value) ? Math.max(0, Math.min(100, Math.round(value))) : 0;
  return (
    <span
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
      aria-valuetext={t("tick.valueText", { n: pct })}
      className={cn("inline-flex h-1.5 w-16 shrink-0 overflow-hidden rounded-full bg-muted forced-color-adjust-none", className)}
    >
      <span aria-hidden className={cn("h-full rounded-full", fillClass)} style={{ width: `${pct}%` }} />
    </span>
  );
}
