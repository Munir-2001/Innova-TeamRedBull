"use client";

import { FlaskConicalIcon, HistoryIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";

import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { simBandText } from "@/lib/sim";

import { useShell } from "./shell-context";

/**
 * Slim amber band under the top bar whenever as_of is not today. In simulation mode it is always
 * shown and names the simulated day and the run ("today" is the simulated day there).
 */
export function ReplayBanner({ asOf: fixedAsOf, backHref }: { asOf?: string; backHref?: string }) {
  const t = useT();
  const shell = useShell();
  const pathname = usePathname();
  const params = useSearchParams();
  const asOf = fixedAsOf ?? shell.asOf;
  const sim = shell.sim;
  if (!sim && !fixedAsOf && asOf === shell.today) return null;
  // Back to today keeps the current screen and filters, dropping only as_of (and the sheet).
  const next = new URLSearchParams(params.toString());
  next.delete("as_of");
  next.delete("line");
  const qs = next.toString();
  const href = backHref ?? `${pathname}${qs ? `?${qs}` : ""}`;
  if (sim) {
    return (
      <div role="status" data-testid="sim-band" className="flex min-h-9 flex-wrap items-center gap-x-2 border-b border-replay-foreground/15 bg-replay px-4 py-1 text-sm text-replay-foreground md:px-6">
        <FlaskConicalIcon className="size-3.5" strokeWidth={1.5} aria-hidden />
        <span>{simBandText(sim, asOf, t)}</span>
        {asOf !== sim.clockDay ? (
          <Link href={href} className="ml-2 font-medium underline underline-offset-4">
            {t("sim.backToClock")}
          </Link>
        ) : null}
      </div>
    );
  }
  return (
    <div role="status" className="flex h-9 items-center gap-2 border-b border-replay-foreground/15 bg-replay px-4 text-sm text-replay-foreground md:px-6">
      <HistoryIcon className="size-3.5" strokeWidth={1.5} aria-hidden />
      <span>
        <span className="font-medium">{t("replay.title")}</span> · {t("replay.viewing", { date: formatDate(asOf) })}
      </span>
      <Link href={href} className="ml-2 font-medium underline underline-offset-4">
        {t("replay.back")}
      </Link>
    </div>
  );
}
