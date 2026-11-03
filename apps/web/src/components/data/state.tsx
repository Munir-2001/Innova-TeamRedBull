"use client";

import type { State } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";
import { STATE_META, stateLabel, TONE_CLASS, type Tone } from "@/lib/state";
import { cn } from "@/lib/utils";

export function ToneDot({ tone, className, label }: { tone: Tone; className?: string; label?: string }) {
  return (
    <span
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn("inline-block size-2 shrink-0 rounded-full", TONE_CLASS[tone].dot, className)}
    />
  );
}

export function StateDot({ state, className }: { state: State; className?: string }) {
  const t = useT();
  return <ToneDot tone={STATE_META[state].tone} label={stateLabel(state, t)} className={className} />;
}

export function TonePill({ tone, children, className }: { tone: Tone; children: React.ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-5 items-center gap-1.5 rounded-md px-2 text-xs font-medium whitespace-nowrap",
        TONE_CLASS[tone].pill,
        className,
      )}
    >
      {children}
    </span>
  );
}

export function StatePill({ state, className }: { state: State; className?: string }) {
  const t = useT();
  const meta = STATE_META[state];
  return (
    <TonePill tone={meta.tone} className={className}>
      <span aria-hidden className={cn("size-1.5 rounded-full", TONE_CLASS[meta.tone].dot)} />
      {stateLabel(state, t)}
    </TonePill>
  );
}
