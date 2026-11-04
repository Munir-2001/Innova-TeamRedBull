"use client";

import { signedWd } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { gapTone, TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

/** Promise − need in working days. Positive = late. */
export function GapBadge({ gapWd, className }: { gapWd: number | null; className?: string }) {
  const t = useT();
  if (gapWd === null) return <span className={cn("text-muted-foreground", className)}>—</span>;
  const tone = gapTone(gapWd);
  return (
    <span
      className={cn("font-mono text-sm whitespace-nowrap tabular-nums", tone === "ok" ? "text-muted-foreground" : TONE_CLASS[tone].text, className)}
      aria-label={gapWd > 0 ? t("gap.late", { n: gapWd }) : t("gap.early", { n: Math.abs(gapWd) })}
    >
      {signedWd(gapWd, t.locale).replace(` ${t("unit.wd")}`, "")}
      <span className="ml-0.5 font-sans text-xs font-normal">{t("unit.wd")}</span>
    </span>
  );
}
