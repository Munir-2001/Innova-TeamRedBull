import { signedWd } from "@/lib/dates";
import { gapTone, TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

/** Promise − need in working days. Positive = late. */
export function GapBadge({ gapWd, className }: { gapWd: number | null; className?: string }) {
  if (gapWd === null) return <span className={cn("text-muted-foreground", className)}>—</span>;
  const tone = gapTone(gapWd);
  return (
    <span
      className={cn("font-mono text-sm whitespace-nowrap tabular-nums", tone === "ok" ? "text-muted-foreground" : TONE_CLASS[tone].text, className)}
      aria-label={gapWd > 0 ? `${gapWd} working days late` : `${Math.abs(gapWd)} working days early`}
    >
      {signedWd(gapWd).replace(" wd", "")}
      <span className="ml-0.5 font-sans text-xs font-normal">wd</span>
    </span>
  );
}
