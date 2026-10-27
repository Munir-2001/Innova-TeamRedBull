import type { PromisePoint } from "@/lib/api/schemas";
import { formatDay } from "@/lib/dates";
import { cn } from "@/lib/utils";

/** Copies of a carbonless set, top to bottom: the white sheet, then the yellow and pink copies. */
export type CopyColour = "sheet" | "yellow" | "pink";
const COPY_ORDER: readonly CopyColour[] = ["sheet", "yellow", "pink"];

export type CarbonCopy = PromisePoint & {
  copy: CopyColour;
  /** How this promise moved against the one before it (the copy underneath). */
  change: "later" | "earlier" | null;
};

/** Newest promise first, at most three copies; the rest are counted. Pure, no mutation. */
export function carbonCopies(promises: readonly PromisePoint[]): { visible: CarbonCopy[]; hidden: number } {
  const newestFirst = [...promises].sort((a, b) => b.known_on.localeCompare(a.known_on));
  const visible = newestFirst.slice(0, COPY_ORDER.length).map((promise, index) => {
    const before = newestFirst[index + 1];
    const change = !before || before.date === promise.date ? null : promise.date > before.date ? "later" : "earlier";
    return { ...promise, copy: COPY_ORDER[index], change } satisfies CarbonCopy;
  });
  return { visible, hidden: Math.max(0, newestFirst.length - COPY_ORDER.length) };
}

const COPY_CLASS: Record<CopyColour, string> = {
  sheet: "bg-card",
  yellow: "bg-muted",
  pink: "bg-muted/60",
};

/** "26.06.2025": dates are typed on the form the way the supplier wrote them. */
function typed(iso: string): string {
  const [year, month, day] = iso.split("-");
  return `${day}.${month}.${year}`;
}

const PEEK = 1.875; // rem of each older copy left showing below the one on top
const SHEET = 4; // rem

/**
 * Promise history as a carbon set: the latest promise typed on the white sheet,
 * earlier promises showing through on the copies below, struck out in carbon ink.
 */
export function CarbonStack({ promises, asOf }: { promises: readonly PromisePoint[]; asOf: string }) {
  const { visible, hidden } = carbonCopies(promises);
  if (visible.length === 0) {
    return (
      <div className="flex h-16 flex-col justify-center rounded-lg border border-dashed px-3">
        <span className="text-xs font-medium text-muted-foreground">Promise</span>
        <span className="text-sm text-muted-foreground">No promise yet</span>
      </div>
    );
  }
  const height = SHEET + (visible.length - 1) * PEEK;
  return (
    <div className="flex flex-col gap-1.5">
      <ol aria-label="Promise copies, newest first" className="relative" style={{ height: `${height}rem` }}>
        {visible.map((p, index) => {
          const top = index === 0;
          return (
            <li
              key={`${p.known_on}-${index}`}
              className={cn(
                "absolute inset-x-0 flex flex-col rounded-lg border px-3 pt-2 pb-2 shadow-xs",
                top ? "justify-between" : "justify-end",
                COPY_CLASS[p.copy],
              )}
              style={{ top: 0, height: `${SHEET + index * PEEK}rem`, zIndex: visible.length - index }}
            >
              {top ? <span className="text-xs font-medium text-muted-foreground">Latest promise</span> : null}
              <span className="flex items-baseline justify-between gap-3">
                {top ? (
                  <span className="text-lg font-semibold tabular-nums">{typed(p.date)}</span>
                ) : (
                  <s className="text-sm text-muted-foreground tabular-nums">
                    <span className="sr-only">Superseded promise </span>
                    {typed(p.date)}
                  </s>
                )}
                <span className={cn("text-xs whitespace-nowrap", top ? "text-muted-foreground" : "text-muted-foreground")}>
                  {p.source === "email" ? "email" : "ERP"} · {formatDay(p.known_on, asOf)}
                  {p.change ? ` · moved ${p.change}` : ""}
                </span>
              </span>
            </li>
          );
        })}
      </ol>
      {hidden ? <span className="text-xs text-muted-foreground">+{hidden} earlier {hidden === 1 ? "promise" : "promises"}</span> : null}
    </div>
  );
}
