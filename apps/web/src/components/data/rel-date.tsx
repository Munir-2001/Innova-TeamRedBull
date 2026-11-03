"use client";

import { formatDate, relativeTo } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/**
 * Every date relative AND absolute: "tra 3 gg lav. · 12/03/2025".
 * A superseded date (`previous`) is shown struck through above it.
 */
export function RelDate({
  date,
  asOf,
  previous,
  emphasis = false,
  className,
}: {
  date: string | null;
  asOf: string;
  previous?: string | null;
  emphasis?: boolean;
  className?: string;
}) {
  const t = useT();
  if (!date) return <span className={cn("text-muted-foreground", className)}>—</span>;
  const rel = relativeTo(date, asOf, t.locale);
  const current = (
    <span className="inline-flex items-baseline gap-1.5">
      <time dateTime={date} className={cn("tabular-nums", emphasis && rel.wd < 0 && "font-medium text-late")}>
        {rel.label}
      </time>
      <span className="text-muted-foreground tabular-nums">· {formatDate(date)}</span>
    </span>
  );
  if (!previous || previous === date) {
    return <span className={cn("inline-flex whitespace-nowrap", className)}>{current}</span>;
  }
  // A superseded promise stays visible, struck through, above the current one.
  return (
    <span className={cn("inline-flex flex-col whitespace-nowrap", className)}>
      <s aria-hidden className="text-[0.6875rem] leading-3.5 text-muted-foreground tabular-nums">
        {formatDate(previous)}
      </s>
      <span className="sr-only">{t("rel.was", { date: formatDate(previous) })}</span>
      {current}
    </span>
  );
}
