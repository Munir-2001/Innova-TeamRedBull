/**
 * Simulation mode (#51, #54): pure helpers for the clock stepper, the band and the /simulation page.
 *
 * In simulation mode the shell's "today" is the simulated day (the agent's clock), so every
 * default as_of, the replay band and the as-of picker follow the clock without other changes.
 */
import type { EnabledSimClock, SimDay } from "@/lib/api/sim";
import { formatDate } from "@/lib/format";
import type { T } from "@/lib/i18n/translate";
import type { Role } from "@/lib/roles";
import { parseDate, toIso } from "@/lib/workdays";

/** What the client shell needs to know about the running simulation (serialisable). */
export type ShellSim = {
  simId: string;
  start: string;
  end: string;
  /** the simulated day (= the shell's "today") */
  clockDay: string;
  /** admin / mrp_controller: may move the clock */
  canMove: boolean;
};

/** Who moves the clock: admin and mrp_controller (a legacy controller is the same stored role). */
export const SIM_CLOCK_ROLES: readonly Role[] = ["admin", "mrp_controller", "controller"];

export function canMoveClock(role: Role): boolean {
  return SIM_CLOCK_ROLES.includes(role);
}

export function shellSim(clock: EnabledSimClock, role: Role): ShellSim {
  return { simId: clock.sim_id, start: clock.start, end: clock.end, clockDay: clock.day, canMove: canMoveClock(role) };
}

export function shiftDay(iso: string, days: number): string {
  return toIso(new Date(parseDate(iso).getTime() + days * 86_400_000));
}

/** "run 7f3a2b": the first characters of the sim id, enough to tell two runs apart. */
export function shortSimId(simId: string): string {
  return simId.slice(0, 6);
}

/** ◀ / ▶: the day to view, between the simulation's first day and the clock; null at the edges. */
export function stepView(asOf: string, direction: -1 | 1, sim: Pick<ShellSim, "start" | "clockDay">): string | null {
  const next = shiftDay(asOf, direction);
  return next < sim.start || next > sim.clockDay ? null : next;
}

/** "Time pass": the clock one calendar day later; null on the simulation's last day. */
export function timePassDay(sim: Pick<ShellSim, "end" | "clockDay">): string | null {
  const next = shiftDay(sim.clockDay, 1);
  return next > sim.end ? null : next;
}

/** A day the clock may jump to: a real date inside the simulation's range. */
export function isSimDay(day: string, sim: Pick<ShellSim, "start" | "end">): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || toIso(parseDate(day)) !== day) return false;
  return day >= sim.start && day <= sim.end;
}

/** 1-based position of `day` in the simulation (the stepper's "day 118 / 261"). */
export function dayNumber(day: string, start: string): number {
  return Math.round((parseDate(day).getTime() - parseDate(start).getTime()) / 86_400_000) + 1;
}

export function daysTotal(start: string, end: string): number {
  return dayNumber(end, start);
}

/**
 * The band: "Simulated day: 17/06/2025 · run 7f3a2b · our estimates · no email is sent", plus
 * "viewing <day>" when an earlier day is open.
 */
export function simBandText(sim: Pick<ShellSim, "simId" | "clockDay">, asOf: string, t: T): string {
  const parts = [t("sim.band", { date: formatDate(sim.clockDay) })];
  if (asOf !== sim.clockDay) parts.push(t("sim.viewing", { date: formatDate(asOf) }));
  parts.push(t("sim.run", { id: shortSimId(sim.simId) }), t("sim.ourEstimates"), t("sim.noEmail"));
  return parts.join(" · ");
}

/** The clock action's error text for an agent status. */
export function clockFailure(status: number, t: T): string {
  if (status === 403) return t("sim.onlyClock");
  if (status === 422) return t("sim.outOfRange");
  return t("sim.clockFailed");
}

export function statusLabel(status: string, t: T): string {
  if (status === "done") return t("sim.status.done");
  if (status === "running") return t("sim.status.running");
  return status;
}

/** The page's table rows: the day files in day order, the clock day marked. */
export type SimRow = SimDay & { isClock: boolean; afterClock: boolean };

export function simRows(days: readonly SimDay[], clockDay: string): SimRow[] {
  return [...days]
    .sort((a, b) => a.day.localeCompare(b.day))
    .map((d) => ({ ...d, isClock: d.day === clockDay, afterClock: d.day > clockDay }));
}

/** The chart's bars: events per day, split by urgency (counts only). */
export function chartData(days: readonly SimDay[]): { day: string; high: number; medium: number; low: number }[] {
  return [...days].sort((a, b) => a.day.localeCompare(b.day)).map((d) => ({ day: d.day, high: d.high, medium: d.medium, low: d.low }));
}

export function totals(days: readonly SimDay[]): { emails: number; events: number; high: number; linkByHand: number } {
  return days.reduce(
    (acc, d) => ({ emails: acc.emails + d.emails, events: acc.events + d.events, high: acc.high + d.high, linkByHand: acc.linkByHand + d.link_by_hand }),
    { emails: 0, events: 0, high: 0, linkByHand: 0 },
  );
}
