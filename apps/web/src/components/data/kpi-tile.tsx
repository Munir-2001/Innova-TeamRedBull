"use client";

import { MinusIcon, TrendingDownIcon, TrendingUpIcon } from "lucide-react";
import Link from "next/link";

import type { Kpi } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";
import { TONE_CLASS, type Tone } from "@/lib/state";
import { cn } from "@/lib/utils";

import { Sparkline } from "./sparkline";

/** Dashboard metric card: label, big number, week-on-week badge, 8-week sparkline. */
export function KpiTile({
  label,
  kpi,
  href,
  hint,
  goodWhenDown = true,
  tone,
}: {
  label: string;
  kpi: Kpi;
  href?: string;
  hint?: string;
  goodWhenDown?: boolean;
  /** Colour the count only when it carries a state (e.g. lines at risk). */
  tone?: Tone;
}) {
  const t = useT();
  const improving = goodWhenDown ? kpi.delta < 0 : kpi.delta > 0;
  const TrendIcon = kpi.delta === 0 ? MinusIcon : kpi.delta > 0 ? TrendingUpIcon : TrendingDownIcon;
  const deltaText = kpi.delta === 0 ? t("kpi.noChange") : `${kpi.delta > 0 ? "+" : "−"}${Math.abs(kpi.delta)}`;
  const body = (
    <>
      <div className="flex items-start justify-between gap-3">
        <span className="text-sm font-medium text-muted-foreground">{label}</span>
        <span
          className={cn(
            "inline-flex h-6 items-center gap-1 rounded-md border px-1.5 text-xs font-medium tabular-nums",
            kpi.delta === 0 ? "text-muted-foreground" : improving ? "text-ok" : "text-late",
          )}
        >
          <TrendIcon className="size-3.5" strokeWidth={2} aria-hidden />
          {deltaText}
        </span>
      </div>
      <span
        className={cn(
          "text-3xl font-semibold tracking-tight tabular-nums",
          tone && kpi.value > 0 && TONE_CLASS[tone].text,
        )}
      >
        {kpi.value}
      </span>
      <div className="flex items-end justify-between gap-3">
        <span className="text-xs text-muted-foreground">{hint ?? t("kpi.vsLastWeek")}</span>
        <span className="max-sm:hidden">
          <Sparkline data={kpi.series} label={`${label}, last 8 weeks`} />
        </span>
      </div>
    </>
  );
  const className =
    "flex flex-col gap-3 rounded-xl border bg-gradient-to-t from-muted/50 to-card p-5 shadow-xs transition-[transform,box-shadow,border-color] duration-200 ease-out";
  return href ? (
    <Link href={href} className={cn(className, "group/kpi hover:-translate-y-0.5 hover:border-foreground/15 hover:shadow-md")}>
      {body}
    </Link>
  ) : (
    <div className={className}>{body}</div>
  );
}

/** Responsive grid of metric cards. */
export function KpiStrip({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("stagger-children grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4", className)}>{children}</div>;
}
