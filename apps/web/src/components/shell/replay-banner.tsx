"use client";

import { HistoryIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";

import { formatLongDay } from "@/lib/dates";

import { useShell } from "./shell-context";

/** Slim amber band under the top bar whenever as_of is not today. */
export function ReplayBanner({ asOf: fixedAsOf, backHref }: { asOf?: string; backHref?: string }) {
  const shell = useShell();
  const pathname = usePathname();
  const params = useSearchParams();
  const asOf = fixedAsOf ?? shell.asOf;
  if (!fixedAsOf && asOf === shell.today) return null;
  // Back to today keeps the current screen and filters, dropping only as_of (and the sheet).
  const next = new URLSearchParams(params.toString());
  next.delete("as_of");
  next.delete("line");
  const qs = next.toString();
  const href = backHref ?? `${pathname}${qs ? `?${qs}` : ""}`;
  return (
    <div role="status" className="flex h-9 items-center gap-2 border-b border-replay-foreground/15 bg-replay px-4 text-sm text-replay-foreground md:px-6">
      <HistoryIcon className="size-3.5" strokeWidth={1.5} aria-hidden />
      <span>
        <span className="font-medium">Replay</span> · Viewing {formatLongDay(asOf)} as it looked then
      </span>
      <Link href={href} className="ml-2 font-medium underline underline-offset-4">
        Back to today
      </Link>
    </div>
  );
}
