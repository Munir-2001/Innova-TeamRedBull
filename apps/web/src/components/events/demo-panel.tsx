"use client";

import { RotateCcwIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { ActionBadge, UrgencyBadge } from "@/components/events/event-badges";
import { ReplayDayPicker } from "@/components/events/replay-day-picker";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import type { DemoCase, DemoRole } from "@/lib/api/events";
import {
  demoCaseHref,
  demoRoleLabel,
  demoTodayHref,
  replayLabel,
  resetMessage,
  type ReplayWindow,
} from "@/lib/demo";
import { localized } from "@/lib/events";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";

import { resetDemo } from "@/app/(app)/events/actions";

/** Demo mode on Today (synthetic package, or real with DEMO_REAL_DATA): replay day, the demo cases and the reset. */
export function DemoPanel({
  asOf,
  window,
  cases,
  missing = [],
  realData = false,
  canReset,
  exitHref,
}: {
  asOf: string;
  window: ReplayWindow;
  cases: DemoCase[];
  /** roles with no case on the scanned days */
  missing?: DemoRole[];
  /** the package is real (DEMO_REAL_DATA=true on the silver Mac) */
  realData?: boolean;
  canReset: boolean;
  exitHref: string;
}) {
  const t = useT();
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
      setMessage({ ok: true, text: resetMessage(result.hidden, result.anchor, t) });
      router.push(demoTodayHref(result.anchor));
    });
  }

  return (
    <section aria-label={t("demo.label")} className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <Badge variant="secondary">{t("demo.label")}</Badge>
          <Badge variant="outline" data-testid="demo-data-badge">
            {realData ? t("top.real") : t("top.synthetic")}
          </Badge>
          <h2 className="text-sm font-semibold" data-testid="replay-label">
            {replayLabel(asOf, t)}
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ReplayDayPicker asOf={asOf} window={window} />
          {canReset ? (
            <Button size="sm" variant="outline" disabled={pending} onClick={reset}>
              <RotateCcwIcon data-icon="inline-start" /> {t("demo.reset")}
            </Button>
          ) : null}
          <Link href={exitHref} className={buttonVariants({ variant: "ghost", size: "sm" })}>
            {t("demo.exit")}
          </Link>
        </div>
      </div>
      {cases.length ? (
        <ul aria-label={t("demo.cases")} className="grid gap-px bg-border sm:grid-cols-2 lg:grid-cols-4">
          {cases.map((c) => (
            <li key={c.role} className="bg-card">
              <Link
                href={demoCaseHref(c)}
                title={t("demo.caseTitle", { key: c.key, date: formatDate(c.as_of) })}
                className="flex h-full flex-col gap-1.5 px-5 py-3 transition-colors hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-none"
              >
                <span className="field-label">{demoRoleLabel(c.role, t)}</span>
                <span className="text-sm">{localized(c.label_text, t)}</span>
                <span className="flex flex-wrap items-center gap-1.5">
                  <UrgencyBadge urgency={c.urgency} />
                  <ActionBadge action={c.action} />
                </span>
                <span className="text-xs text-muted-foreground">{formatDate(c.as_of)}</span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="px-5 py-3 text-sm text-muted-foreground">{t("demo.noCases")}</p>
      )}
      {missing.length ? (
        <p className="border-t px-5 py-2.5 text-sm text-muted-foreground" data-testid="demo-missing">
          {t("demo.missing", { roles: missing.map((r) => demoRoleLabel(r, t)).join(", ") })}
        </p>
      ) : null}
      {message ? (
        <p role={message.ok ? "status" : "alert"} className={message.ok ? "border-t px-5 py-2.5 text-sm text-muted-foreground" : "border-t px-5 py-2.5 text-sm text-destructive"}>
          {message.text}
        </p>
      ) : null}
      <p className="border-t px-5 py-2.5 text-xs text-muted-foreground">
        {realData ? t("demo.noteReal") : t("demo.note")}
      </p>
    </section>
  );
}
