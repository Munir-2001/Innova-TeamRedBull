/** Demo mode (#12): pure helpers for the replay-day picker, the demo cases and the reset. */
import type { DemoCase, DemoRole } from "@/lib/api/events";
import { AS_OF_PARAM } from "@/lib/asof";
import { formatDate } from "@/lib/format";
import type { T } from "@/lib/i18n/translate";
import { can } from "@/lib/roles";

export const DEMO_PARAM = "demo";
export const WINDOW_START = "2025-01-01";
export const WINDOW_END = "2025-12-31";

export type ReplayWindow = { start: string; end: string };

type Raw = Record<string, string | string[] | undefined>;

/** `?demo=1` turns demo mode on (the page also requires a synthetic package). */
export function isDemoParam(raw: Raw): boolean {
  const value = raw[DEMO_PARAM];
  return (Array.isArray(value) ? value[0] : value) === "1";
}

/** Replay days: 2025, never after the package's export date nor today. Null when empty. */
export function replayWindow(exportDate: string, today: string): ReplayWindow | null {
  const end = [WINDOW_END, exportDate, today].reduce((a, b) => (b < a ? b : a));
  return end < WINDOW_START ? null : { start: WINDOW_START, end };
}

export function inWindow(day: string, window: ReplayWindow): boolean {
  return day >= window.start && day <= window.end;
}

/** "Replay: 16/06/2025 — our estimates on history". */
export function replayLabel(asOf: string, t: T): string {
  return t("demo.replay", { date: formatDate(asOf) });
}

/** The same path and query with as_of set to `day` (every other param kept). */
export function replayDayHref(pathname: string, query: string, day: string): string {
  const params = new URLSearchParams(query);
  params.set(AS_OF_PARAM, day);
  return `${pathname}?${params.toString()}`;
}

/** Today in demo mode on a day: `/?demo=1&as_of=<day>`. */
export function demoTodayHref(day: string): string {
  return `/?${DEMO_PARAM}=1&${AS_OF_PARAM}=${day}`;
}

/** The event detail of a demo case, at the case's own day, staying in demo mode. */
export function demoCaseHref(c: Pick<DemoCase, "key" | "as_of">): string {
  return `/events/${c.key}?${AS_OF_PARAM}=${c.as_of}&${DEMO_PARAM}=1`;
}

/** Add `demo=1` to an internal href when demo mode is on. */
export function withDemo(href: string, demo: boolean): string {
  if (!demo) return href;
  const [path, query = ""] = href.split("?");
  const params = new URLSearchParams(query);
  params.set(DEMO_PARAM, "1");
  return `${path}?${params.toString()}`;
}

export function demoRoleLabel(role: DemoRole, t: T): string {
  return t(`demoRole.${role}`);
}

/** Who may reset the demo: the capability `reset_demo` (planner/buyer, mrp_controller, admin). */
export function canResetDemo(user: { capabilities: readonly string[] }): boolean {
  return can(user, "reset_demo");
}

/** One line after a reset: what it hid and where it went back to. */
export function resetMessage(hidden: number, anchor: string, t: T): string {
  return t.n("demo.resetDone", hidden, { date: formatDate(anchor) });
}
