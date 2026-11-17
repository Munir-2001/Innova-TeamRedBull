"use client";

import { CalendarSearchIcon, ChevronLeftIcon, ChevronRightIcon, FastForwardIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useTransition } from "react";
import { toast } from "sonner";

import { setSimClock } from "@/app/(app)/simulation/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { AS_OF_PARAM, withAsOf } from "@/lib/asof";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { dayNumber, daysTotal, isSimDay, stepView, timePassDay, type ShellSim } from "@/lib/sim";

/**
 * Top-bar clock of simulation mode (admin, mrp_controller): ◀ / ▶ view the previous or next day
 * up to the simulated day; "Time pass" moves the clock one calendar day on; "Jump to day" sets it.
 * Moving the clock appends one audit row through the agent; nothing is sent.
 */
export function SimClock({ sim, asOf }: { sim: ShellSim; asOf: string }) {
  const t = useT();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [pending, startTransition] = useTransition();
  const [jumpOpen, setJumpOpen] = useState(false);
  const [jumpDay, setJumpDay] = useState(sim.clockDay);

  const here = (day: string) => {
    const query = params.toString();
    return withAsOf(`${pathname}${query ? `?${query}` : ""}`, day, sim.clockDay);
  };
  const prev = stepView(asOf, -1, sim);
  const next = stepView(asOf, 1, sim);
  const passTo = timePassDay(sim);

  function moveClock(day: string) {
    startTransition(async () => {
      const result = await setSimClock(day);
      if (!result.ok) {
        toast.error(result.error);
        return;
      }
      setJumpOpen(false);
      // the new clock day is the default as_of: drop the param, keep the screen and filters
      const kept = new URLSearchParams(params.toString());
      kept.delete(AS_OF_PARAM);
      const qs = kept.toString();
      router.push(`${pathname}${qs ? `?${qs}` : ""}`);
      router.refresh();
    });
  }

  return (
    <div className="flex items-center gap-1" data-testid="sim-clock" aria-busy={pending}>
      <Button variant="ghost" size="icon-sm" aria-label={t("sim.prevDay")} disabled={!prev || pending} onClick={() => prev && router.push(here(prev))}>
        <ChevronLeftIcon aria-hidden />
      </Button>
      <span className="text-sm font-medium tabular-nums">{formatDate(asOf)}</span>
      <Button variant="ghost" size="icon-sm" aria-label={t("sim.nextDay")} disabled={!next || pending} onClick={() => next && router.push(here(next))}>
        <ChevronRightIcon aria-hidden />
      </Button>
      <span className="text-xs text-muted-foreground tabular-nums max-lg:hidden">
        {t("sim.dayOf", { n: dayNumber(sim.clockDay, sim.start), total: daysTotal(sim.start, sim.end) })}
      </span>
      <Button
        variant="outline"
        size="sm"
        disabled={!passTo || pending}
        title={passTo ? t("sim.timePassTitle") : t("sim.lastDay")}
        onClick={() => passTo && moveClock(passTo)}
      >
        <FastForwardIcon aria-hidden />
        <span className="max-md:sr-only">{t("sim.timePass")}</span>
      </Button>
      <Popover open={jumpOpen} onOpenChange={setJumpOpen}>
        <PopoverTrigger render={<Button variant="outline" size="sm" disabled={pending} />}>
          <CalendarSearchIcon aria-hidden />
          <span className="max-md:sr-only">{t("sim.jump")}</span>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-auto p-3">
          <form
            className="flex items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (isSimDay(jumpDay, sim)) moveClock(jumpDay);
              else toast.error(t("sim.outOfRange"));
            }}
          >
            <Input
              type="date"
              aria-label={t("sim.jump")}
              value={jumpDay}
              min={sim.start}
              max={sim.end}
              onChange={(event) => setJumpDay(event.target.value)}
              className="w-40"
            />
            <Button type="submit" size="sm" disabled={pending}>
              {t("sim.jumpGo")}
            </Button>
          </form>
        </PopoverContent>
      </Popover>
    </div>
  );
}
