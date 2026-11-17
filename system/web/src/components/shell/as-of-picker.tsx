"use client";

import { CalendarIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useTransition } from "react";

import { Calendar } from "@/components/ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { withAsOf } from "@/lib/asof";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { dayPickerLocale } from "@/lib/i18n/day-picker";
import { parseDate, toIso } from "@/lib/workdays";
import { cn } from "@/lib/utils";

import { useShell } from "./shell-context";

function shiftDays(iso: string, days: number): string {
  return toIso(new Date(parseDate(iso).getTime() + days * 86_400_000));
}

/** as_of lives in the URL so any replay view can be shared. Default = today. */
export function AsOfPicker() {
  const t = useT();
  const { asOf, today, dataStart, dataEnd, sim } = useShell();
  // in simulation mode "today" is the simulated day: never call it today
  const todayLabel = sim ? t("sim.clock") : t("asof.today");
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [open, setOpen] = useState(false);
  const [pending, startTransition] = useTransition();

  function go(next: string) {
    setOpen(false);
    const query = searchParams.toString();
    startTransition(() => router.push(withAsOf(`${pathname}${query ? `?${query}` : ""}`, next, today)));
  }

  const presets = [
    { label: todayLabel, value: today },
    { label: t("asof.weekEarlier"), value: shiftDays(asOf, -7) },
    { label: t("asof.monthEarlier"), value: shiftDays(asOf, -30) },
    { label: t("asof.endOfData"), value: dataEnd },
  ].filter((p) => p.value >= dataStart && p.value <= today);

  const replay = asOf !== today;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label={t("asof.label", { date: formatDate(asOf) })}
        className={cn(
          "inline-flex h-8 items-center gap-2 rounded-md border bg-background px-2.5 text-sm font-medium shadow-xs transition-colors hover:bg-accent",
          replay && "border-replay-foreground/30 bg-replay text-replay-foreground hover:bg-replay/80",
          pending && "opacity-60",
        )}
      >
        <CalendarIcon className="size-4 shrink-0 opacity-70" strokeWidth={1.75} aria-hidden />
        <span className="tabular-nums">{asOf === today && !sim ? t("asof.today") : formatDate(asOf)}</span>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-auto p-0">
        <div className="flex">
          <div className="flex w-36 flex-col gap-0.5 border-r p-2">
            {presets.map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => go(p.value)}
                className={cn(
                  "rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent",
                  p.value === asOf && "bg-accent font-medium",
                )}
              >
                {p.label}
              </button>
            ))}
          </div>
          <Calendar
            mode="single"
            selected={parseDate(asOf)}
            defaultMonth={parseDate(asOf)}
            captionLayout="dropdown"
            startMonth={parseDate(dataStart)}
            endMonth={parseDate(today)}
            disabled={[{ before: parseDate(dataStart) }, { after: parseDate(today) }]}
            weekStartsOn={1}
            locale={dayPickerLocale(t.locale)}
            timeZone="UTC"
            onSelect={(date) => date && go(toIso(date))}
          />
        </div>
      </PopoverContent>
    </Popover>
  );
}
