"use client";

import type { PromisePoint } from "@/lib/api/schemas";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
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
  const t = useT();
  const { x, ordered, slips } = promiseChartModel(props);
  const { orderDate, needDate, asOf, receivedOn } = props;
  const latest = ordered.at(-1);
  const summary = latest
    ? t.n("chart.summary", ordered.length, { latest: formatDate(latest.date), need: formatDate(needDate) })
    : t("chart.noPromise", { need: formatDate(needDate) });
  return (
    <figure className="flex flex-col gap-2">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full overflow-visible" role="img" aria-label={t("chart.aria", { summary })}>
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
          {t("chart.ordered", { date: formatDate(orderDate) })}
        </text>

        {/* need date */}
        <line x1={x(needDate)} x2={x(needDate)} y1={14} y2={TRACK_Y + 8} stroke="var(--foreground)" strokeWidth={1} />
        <text x={x(needDate)} y={12} textAnchor="middle" className="fill-foreground text-[15px] font-medium">
          {t("chart.need", { date: formatDate(needDate) })}
        </text>

        {/* as_of marker */}
        <line x1={x(asOf)} x2={x(asOf)} y1={24} y2={TRACK_Y + 8} stroke="var(--primary)" strokeWidth={1} strokeDasharray="3 3" />
        <text x={x(asOf)} y={TRACK_Y + 46} textAnchor="middle" className="fill-primary text-[15px]">
          {t("chart.asOf", { date: formatDate(asOf) })}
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
                <title>{t("chart.promiseTitle", { source: p.source === "email" ? t("chart.email") : t("chart.erp"), date: formatDate(p.date), known: formatDate(p.known_on) })}</title>
              </circle>
              {isLatest ? (
                <text x={x(p.date)} y={TRACK_Y + 24} textAnchor="middle" className="text-[15px] font-medium" fill={color}>
                  {formatDate(p.date)}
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
                  {formatDate(p.date)}
                </text>
              )}
            </g>
          );
        })}

        {receivedOn ? (
          <g>
            <circle cx={x(receivedOn)} cy={TRACK_Y} r={5} fill="var(--foreground)" />
            <text x={x(receivedOn)} y={TRACK_Y - 12} textAnchor="middle" className="fill-foreground text-[15px]">
              {t("chart.received", { date: formatDate(receivedOn) })}
            </text>
          </g>
        ) : null}
      </svg>
      <figcaption className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full bg-muted-foreground" /> {t("chart.emailPromise")}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full border border-muted-foreground" /> {t("chart.erpDate")}
        </span>
        <span>{summary}</span>
      </figcaption>
    </figure>
  );
}
