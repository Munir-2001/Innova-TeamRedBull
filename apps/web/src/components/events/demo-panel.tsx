"use client";

import { RotateCcwIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { ActionBadge, UrgencyBadge } from "@/components/events/event-badges";
import { ReplayDayPicker } from "@/components/events/replay-day-picker";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import type { DemoCase } from "@/lib/api/events";
import { formatLongDay } from "@/lib/dates";
import {
  DEMO_ROLE_LABEL,
  demoCaseHref,
  demoTodayHref,
  replayLabel,
  resetMessage,
  type ReplayWindow,
} from "@/lib/demo";

import { resetDemo } from "@/app/(app)/events/actions";

/** Demo mode on Today (synthetic package only): replay day, the demo cases and the reset. */
export function DemoPanel({
  asOf,
  window,
  cases,
  canReset,
  exitHref,
}: {
  asOf: string;
  window: ReplayWindow;
  cases: DemoCase[];
  canReset: boolean;
  exitHref: string;
}) {
  const router = useRouter();
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [pending, startTransition] = useTransition();

  function reset() {
    setMessage(null);
    startTransition(async () => {
      const result = await resetDemo();
      if (!result.ok) {
        setMessage({ ok: false, text: result.error });
        return;
      }
      setMessage({ ok: true, text: resetMessage(result.hidden, result.anchor) });
      router.push(demoTodayHref(result.anchor));
    });
  }

  return (
    <section aria-label="Demo" className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <Badge variant="secondary">Demo</Badge>
          <h2 className="text-sm font-semibold" data-testid="replay-label">
            {replayLabel(asOf)}
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ReplayDayPicker asOf={asOf} window={window} />
          {canReset ? (
            <Button size="sm" variant="outline" disabled={pending} onClick={reset}>
              <RotateCcwIcon data-icon="inline-start" /> Reset demo
            </Button>
          ) : null}
          <Link href={exitHref} className={buttonVariants({ variant: "ghost", size: "sm" })}>
            Exit demo
          </Link>
        </div>
      </div>
      {cases.length ? (
        <ul aria-label="Demo cases" className="grid gap-px bg-border sm:grid-cols-2 lg:grid-cols-4">
          {cases.map((c) => (
            <li key={c.role} className="bg-card">
              <Link
                href={demoCaseHref(c)}
                className="flex h-full flex-col gap-1.5 px-5 py-3 transition-colors hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-none"
              >
                <span className="field-label">{DEMO_ROLE_LABEL[c.role]}</span>
                <span className="text-sm">{c.label}</span>
                <span className="flex flex-wrap items-center gap-1.5">
                  <UrgencyBadge urgency={c.urgency} />
                  <ActionBadge action={c.action} />
                </span>
                <span className="text-xs text-muted-foreground">
                  <span className="font-mono">{c.key}</span> · {formatLongDay(c.as_of)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="px-5 py-3 text-sm text-muted-foreground">No demo case found in this package.</p>
      )}
      {message ? (
        <p role={message.ok ? "status" : "alert"} className={message.ok ? "border-t px-5 py-2.5 text-sm text-muted-foreground" : "border-t px-5 py-2.5 text-sm text-destructive"}>
          {message.text}
        </p>
      ) : null}
      <p className="border-t px-5 py-2.5 text-xs text-muted-foreground">
        Synthetic data. Reset hides the demo cases&apos; decisions (the audit log keeps every entry) and goes back to the anchor day.
      </p>
    </section>
  );
}
