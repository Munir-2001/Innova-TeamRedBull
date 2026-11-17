"use client";

import { XIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useTransition } from "react";

import { Button } from "@/components/ui/button";
import { COUNTER_PARAMS, counterActive, toggleCounter, type TodayCounter } from "@/lib/events";
import { useT } from "@/lib/i18n/client";
import { TONE_CLASS, type Tone } from "@/lib/state";
import { cn } from "@/lib/utils";

export type CounterView = { counter: TodayCounter; label: string; value: number; tone?: Tone };

/**
 * The day's counts, each one a filter: In ritardo / Confermato / Domanda aperta set the planner
 * group (first row, when the agent sends it), Annunciato / Previsto set the source, Alta / Media /
 * Bassa toggle an urgency, Collega a mano keeps the items whose link needs a planner. URL-backed,
 * so a filtered view is shareable; "Clear filters" resets them all together.
 */
export function TodayCounters({ groups = [], counters }: { groups?: CounterView[]; counters: CounterView[] }) {
  const t = useT();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [pending, startTransition] = useTransition();

  function go(next: URLSearchParams) {
    next.delete("line");
    const qs = next.toString();
    startTransition(() => router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false }));
  }

  const anyActive = [...groups, ...counters].some((c) => counterActive(params, c.counter));

  function tile(c: CounterView) {
    const active = counterActive(params, c.counter);
    return (
      <button
        key={`${c.counter.param}-${c.counter.value}`}
        type="button"
        aria-pressed={active}
        onClick={() => go(toggleCounter(params, c.counter))}
        className={cn(
          "flex min-w-0 flex-col items-start gap-0.5 rounded-lg border bg-card px-3.5 py-2 text-left shadow-xs transition-colors outline-none hover:bg-muted/60 focus-visible:ring-[3px] focus-visible:ring-ring/50",
          active && "border-foreground/60 bg-muted ring-1 ring-foreground/60",
        )}
      >
        <span className="field-label first-letter:uppercase">{c.label}</span>
        <span className={cn("text-lg font-semibold tabular-nums", c.tone && TONE_CLASS[c.tone].text)}>{c.value}</span>
      </button>
    );
  }

  return (
    <div className={cn("flex flex-col gap-2", pending && "opacity-70")} aria-busy={pending}>
      {groups.length ? (
        <div role="group" aria-label={t("today.groups")} className="grid grid-cols-3 gap-2 lg:max-w-2xl">
          {groups.map(tile)}
        </div>
      ) : null}
      <div role="group" aria-label={t("today.counters")} className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:max-w-4xl lg:grid-cols-6">
        {counters.map(tile)}
      </div>
      {anyActive ? (
        <Button
          variant="ghost"
          className="w-fit pointer-coarse:h-9"
          onClick={() => {
            const next = new URLSearchParams(params.toString());
            COUNTER_PARAMS.forEach((p) => next.delete(p));
            go(next);
          }}
        >
          <XIcon data-icon="inline-start" /> {t("today.clearFilters")}
        </Button>
      ) : null}
    </div>
  );
}
