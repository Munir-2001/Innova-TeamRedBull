import { TONE_CLASS, type Tone } from "@/lib/state";
import { cn } from "@/lib/utils";

/** One question per screen, answered at the top: a sentence and a few numbers. */
export function PageIntro({
  sentence,
  stats = [],
  children,
}: {
  sentence: React.ReactNode;
  stats?: { label: string; value: number | string; tone?: Tone }[];
  children?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="flex flex-col gap-3">
        <p className="max-w-4xl text-2xl leading-snug font-semibold tracking-tight text-balance">{sentence}</p>
        {stats.length ? (
          <dl className="flex flex-wrap gap-2">
            {stats.map((s) => (
              <div key={s.label} className="flex min-w-32 flex-col gap-0.5 rounded-lg border bg-card px-3.5 py-2 shadow-xs">
                <dt className="field-label first-letter:uppercase">{s.label}</dt>
                <dd className={cn("text-lg font-semibold tabular-nums", s.tone && TONE_CLASS[s.tone].text)}>{s.value}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </div>
      {children}
    </div>
  );
}
