/** Pure helpers of the CSV / PDF exports (Today list, decision log): links and query checks. */
import { MODES, URGENCIES, type ArrivalMode, type Urgency } from "@/lib/api/events";
import { resolveAsOf } from "@/lib/asof";
import { SOURCE_FILTERS, type SourceFilter } from "@/lib/events";
import type { Locale } from "@/lib/i18n/config";
import { parseDate, toIso } from "@/lib/workdays";

export const EXPORT_FORMATS = ["csv", "pdf"] as const;
export type ExportFormat = (typeof EXPORT_FORMATS)[number];
export const EXPORT_KINDS = ["today", "decisions"] as const;
export type ExportKind = (typeof EXPORT_KINDS)[number];
/** The agent refuses longer ranges too (366 days). */
export const MAX_RANGE_DAYS = 366;
export const DEFAULT_RANGE_DAYS = 30;

export type TodayExport = { kind: "today"; format: ExportFormat; asOf: string; mode: ArrivalMode; source: SourceFilter; urgency: Urgency[] };
export type DecisionsExport = { kind: "decisions"; format: ExportFormat; start: string; end: string };
export type ExportQuery = TodayExport | DecisionsExport;

const ISO = /^\d{4}-\d{2}-\d{2}$/;

function isIsoDate(value: string | null): value is string {
  return value !== null && ISO.test(value) && toIso(parseDate(value)) === value;
}

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}

function daysBetween(start: string, end: string): number {
  return Math.round((parseDate(end).getTime() - parseDate(start).getTime()) / 86_400_000);
}

/** Null when the range can be exported, else why not (a message key suffix). */
export function rangeError(start: string, end: string, today: string): "invalid" | "order" | "future" | "long" | null {
  if (!isIsoDate(start) || !isIsoDate(end)) return "invalid";
  if (start > end) return "order";
  if (end > today) return "future";
  if (daysBetween(start, end) >= MAX_RANGE_DAYS) return "long";
  return null;
}

/** The last `DEFAULT_RANGE_DAYS` days up to as_of. */
export function defaultRange(asOf: string): { start: string; end: string } {
  return { start: toIso(new Date(parseDate(asOf).getTime() - (DEFAULT_RANGE_DAYS - 1) * 86_400_000)), end: asOf };
}

/** The web route's query, validated (unknown values fall back, a bad range is refused). */
export function parseExportQuery(kind: string, params: URLSearchParams, today: string): ExportQuery | null {
  const format = params.get("format");
  if (!(EXPORT_FORMATS as readonly string[]).includes(format ?? "")) return null;
  const fmt = format as ExportFormat;
  if (kind === "today") {
    return {
      kind,
      format: fmt,
      asOf: resolveAsOf(params.get("as_of"), today),
      mode: pick(params.get("mode"), MODES, "announced"),
      source: pick(params.get("source"), SOURCE_FILTERS, "all"),
      urgency: URGENCIES.filter((u) => params.getAll("urgency").includes(u)),
    };
  }
  if (kind === "decisions") {
    const start = params.get("start") ?? "";
    const end = params.get("end") ?? "";
    return rangeError(start, end, today) ? null : { kind, format: fmt, start, end };
  }
  return null;
}

/** The agent path of an export, in the UI language. */
export function agentExportPath(query: ExportQuery, lang: Locale): string {
  const params = new URLSearchParams({ lang });
  if (query.kind === "today") {
    params.set("as_of", query.asOf);
    params.set("mode", query.mode);
    params.set("source", query.source);
    query.urgency.forEach((u) => params.append("urgency", u));
  } else {
    params.set("start", query.start);
    params.set("end", query.end);
  }
  return `/ui/exports/${query.kind}.${query.format}?${params.toString()}`;
}

/** The web link of an export (the route adds the token and the language). */
export function exportHref(query: ExportQuery): string {
  const params = new URLSearchParams({ format: query.format });
  if (query.kind === "today") {
    params.set("as_of", query.asOf);
    if (query.mode !== "announced") params.set("mode", query.mode);
    if (query.source !== "all") params.set("source", query.source);
    query.urgency.forEach((u) => params.append("urgency", u));
  } else {
    params.set("start", query.start);
    params.set("end", query.end);
  }
  return `/api/exports/${query.kind}?${params.toString()}`;
}
