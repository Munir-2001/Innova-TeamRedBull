import type { PromisePoint } from "@/lib/api/schemas";
import { formatDay } from "@/lib/dates";
import { parseDate } from "@/lib/workdays";

const W = 640;
const H = 148;
const PAD_X = 28;
const TRACK_Y = 78;
const DAY = 86_400_000;

export type PromiseChartProps = {
  orderDate: string;
  needDate: string;
  asOf: string;
  receivedOn: string | null;
  promises: PromisePoint[];
};

/** Pure geometry, unit-tested: maps dates to x and builds the slip arrows. */
export function promiseChartModel({ orderDate, needDate, asOf, receivedOn, promises }: PromiseChartProps) {
  const dates = [orderDate, needDate, asOf, ...(receivedOn ? [receivedOn] : []), ...promises.map((p) => p.date)];
  const times = dates.map((d) => parseDate(d).getTime());
  const min = Math.min(...times);
  const max = Math.max(...times);
  const span = Math.max(max - min, 7 * DAY);
  const pad = span * 0.04;
  const x = (iso: string) => PAD_X + ((parseDate(iso).getTime() - (min - pad)) / (span + 2 * pad)) * (W - 2 * PAD_X);
  const ordered = [...promises].sort((a, b) => a.known_on.localeCompare(b.known_on));
  const slips = ordered.slice(1).map((p, i) => ({ from: ordered[i], to: p, later: p.date > ordered[i].date }));
  return { x, ordered, slips };
}

/** Order date → receipt; need date as a vertical line; each promise a dot; slips as arrows. */
export function PromiseChart(props: PromiseChartProps) {
  const { x, ordered, slips } = promiseChartModel(props);
  const { orderDate, needDate, asOf, receivedOn } = props;
  const latest = ordered.at(-1);
  const summary = latest
    ? `${ordered.length} promise${ordered.length > 1 ? "s" : ""}; latest ${formatDay(latest.date)} vs need ${formatDay(needDate)}`
    : `No supplier promise yet; need ${formatDay(needDate)}`;
  return (
    <figure className="flex flex-col gap-2">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full overflow-visible" role="img" aria-label={`Promise history: ${summary}`}>
        <defs>
          <marker id="slip-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0,0 L8,4 L0,8 z" fill="var(--late)" />
          </marker>
          <marker id="pull-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0,0 L8,4 L0,8 z" fill="var(--ok)" />
          </marker>
        </defs>
        {/* baseline from order date to receipt (or as_of) */}
        <line x1={x(orderDate)} x2={x(receivedOn ?? asOf)} y1={TRACK_Y} y2={TRACK_Y} stroke="var(--rule)" strokeWidth={1} />
        <circle cx={x(orderDate)} cy={TRACK_Y} r={3} fill="var(--muted-foreground)" />
        <text x={x(orderDate)} y={TRACK_Y + 22} textAnchor="middle" className="fill-muted-foreground text-[15px]">
          Ordered {formatDay(orderDate)}
        </text>

        {/* need date */}
        <line x1={x(needDate)} x2={x(needDate)} y1={14} y2={TRACK_Y + 8} stroke="var(--foreground)" strokeWidth={1} />
        <text x={x(needDate)} y={12} textAnchor="middle" className="fill-foreground text-[15px] font-medium">
          Need {formatDay(needDate)}
        </text>

        {/* as_of marker */}
        <line x1={x(asOf)} x2={x(asOf)} y1={24} y2={TRACK_Y + 8} stroke="var(--primary)" strokeWidth={1} strokeDasharray="3 3" />
        <text x={x(asOf)} y={TRACK_Y + 46} textAnchor="middle" className="fill-primary text-[15px]">
          as of {formatDay(asOf)}
        </text>

        {/* slips */}
        {slips.map((s, i) => {
          const x1 = x(s.from.date);
          const x2 = x(s.to.date);
          const lift = 18 + Math.min(24, Math.abs(x2 - x1) / 6);
          return (
            <path
              key={i}
              d={`M${x1},${TRACK_Y - 7} Q${(x1 + x2) / 2},${TRACK_Y - lift - 7} ${x2},${TRACK_Y - 7}`}
              fill="none"
              stroke={s.later ? "var(--late)" : "var(--ok)"}
              strokeWidth={1.25}
              markerEnd={s.later ? "url(#slip-arrow)" : "url(#pull-arrow)"}
            />
          );
        })}

        {/* promises */}
        {ordered.map((p, i) => {
          const isLatest = i === ordered.length - 1;
          const late = p.date > needDate;
          // Earlier promises are carbon impressions; only the latest carries the state colour.
          const color = isLatest ? (late ? "var(--late)" : "var(--ok)") : "var(--carbon)";
          return (
            <g key={`${p.known_on}-${i}`}>
              <circle
                cx={x(p.date)}
                cy={TRACK_Y}
                r={isLatest ? 5 : 4}
                fill={p.source === "email" ? color : "var(--card)"}
                stroke={color}
                strokeWidth={1.5}
              >
                <title>{`${p.source === "email" ? "Email" : "ERP"} promise ${formatDay(p.date)}, known ${formatDay(p.known_on)}`}</title>
              </circle>
              {isLatest ? (
                <text x={x(p.date)} y={TRACK_Y + 24} textAnchor="middle" className="text-[15px] font-medium" fill={color}>
                  {formatDay(p.date)}
                </text>
              ) : (
                // an earlier promise: its date left as a carbon impression, offset like a copy underneath
                <text
                  x={x(p.date) + 3}
                  y={TRACK_Y + 26}
                  textAnchor="middle"
                  className="text-[14px] line-through"
                  fill="var(--carbon)"
                  aria-hidden
                >
                  {formatDay(p.date)}
                </text>
              )}
            </g>
          );
        })}

        {receivedOn ? (
          <g>
            <circle cx={x(receivedOn)} cy={TRACK_Y} r={5} fill="var(--foreground)" />
            <text x={x(receivedOn)} y={TRACK_Y - 12} textAnchor="middle" className="fill-foreground text-[15px]">
              Received {formatDay(receivedOn)}
            </text>
          </g>
        ) : null}
      </svg>
      <figcaption className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full bg-muted-foreground" /> email promise
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full border border-muted-foreground" /> ERP date
        </span>
        <span>{summary}</span>
      </figcaption>
    </figure>
  );
}
