"use client";

import { CalendarIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useTransition } from "react";

import { buttonVariants } from "@/components/ui/button";
import { Calendar } from "@/components/ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { replayDayHref, type ReplayWindow } from "@/lib/demo";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { dayPickerLocale } from "@/lib/i18n/day-picker";
import { cn } from "@/lib/utils";
import { parseDate, toIso } from "@/lib/workdays";

/** Pick the replay day of Today within the window; as_of stays in the URL, other params kept. */
export function ReplayDayPicker({ asOf, window }: { asOf: string; window: ReplayWindow }) {
  const t = useT();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [open, setOpen] = useState(false);
  const [pending, startTransition] = useTransition();

  function go(day: string) {
    setOpen(false);
    startTransition(() => router.push(replayDayHref(pathname, searchParams.toString(), day)));
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label={t("demo.dayLabel", { date: formatDate(asOf) })}
        className={cn(buttonVariants({ variant: "outline", size: "sm" }), pending && "opacity-60")}
      >
        <CalendarIcon aria-hidden />
        {t("demo.changeDay")}
      </PopoverTrigger>
      <PopoverContent align="end" className="w-auto p-0">
        <Calendar
          mode="single"
          selected={parseDate(asOf)}
          defaultMonth={parseDate(asOf)}
          captionLayout="dropdown"
          startMonth={parseDate(window.start)}
          endMonth={parseDate(window.end)}
          disabled={[{ before: parseDate(window.start) }, { after: parseDate(window.end) }]}
          weekStartsOn={1}
          locale={dayPickerLocale(t.locale)}
          timeZone="UTC"
          onSelect={(date) => date && go(toIso(date))}
        />
      </PopoverContent>
    </Popover>
  );
}
