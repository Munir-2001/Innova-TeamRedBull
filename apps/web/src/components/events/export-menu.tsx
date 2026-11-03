"use client";

import { DownloadIcon } from "lucide-react";
import { useId, useState } from "react";

import { buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { ArrivalMode, Urgency } from "@/lib/api/events";
import type { SourceFilter } from "@/lib/events";
import { defaultRange, EXPORT_FORMATS, exportHref, rangeError } from "@/lib/exports";
import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

const linkClass = buttonVariants({ variant: "outline", size: "sm" });

/** CSV / PDF of the day's list (current filters) and of the decision log for a date range. */
export function ExportMenu({
  asOf,
  today,
  mode,
  source,
  urgency,
}: {
  asOf: string;
  today: string;
  mode: ArrivalMode;
  source: SourceFilter;
  urgency: Urgency[];
}) {
  const t = useT();
  const id = useId();
  const [range, setRange] = useState(() => defaultRange(asOf));
  const error = rangeError(range.start, range.end, today);

  return (
    <Popover>
      <PopoverTrigger className={cn(buttonVariants({ variant: "outline", size: "sm" }))}>
        <DownloadIcon data-icon="inline-start" aria-hidden />
        {t("export.button")}
      </PopoverTrigger>
      <PopoverContent align="end" className="flex w-80 flex-col gap-4 p-4">
        <section aria-label={t("export.today")} className="flex flex-col gap-2">
          <span className="text-sm font-medium">{t("export.today")}</span>
          <span className="text-xs text-muted-foreground">{t("export.todayHint")}</span>
          <div className="flex gap-2">
            {EXPORT_FORMATS.map((format) => (
              <a key={format} href={exportHref({ kind: "today", format, asOf, mode, source, urgency })} download className={linkClass}>
                {t(`export.${format}`)}
              </a>
            ))}
          </div>
        </section>
        <section aria-label={t("export.decisions")} className="flex flex-col gap-2 border-t pt-4">
          <span className="text-sm font-medium">{t("export.decisions")}</span>
          <div className="flex gap-2">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-start`}>{t("export.from")}</Label>
              <Input id={`${id}-start`} type="date" value={range.start} max={today} onChange={(e) => setRange({ ...range, start: e.target.value })} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-end`}>{t("export.to")}</Label>
              <Input id={`${id}-end`} type="date" value={range.end} max={today} onChange={(e) => setRange({ ...range, end: e.target.value })} />
            </div>
          </div>
          {error ? (
            <p role="alert" className="text-xs text-destructive">
              {t(`export.range.${error}`)}
            </p>
          ) : (
            <div className="flex gap-2">
              {EXPORT_FORMATS.map((format) => (
                <a key={format} href={exportHref({ kind: "decisions", format, ...range })} download className={linkClass}>
                  {t(`export.decisions.${format}`)}
                </a>
              ))}
            </div>
          )}
        </section>
      </PopoverContent>
    </Popover>
  );
}
