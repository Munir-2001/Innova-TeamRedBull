/** Simulation mode (#51, #54): who moves the clock, and to which days. */
import { isRealDate } from "@/lib/asof";
import type { Role } from "@/lib/roles";

/** Who moves the clock: admin and mrp_controller (a legacy controller is the same stored role). */
export const SIM_CLOCK_ROLES: readonly Role[] = ["admin", "mrp_controller", "controller"];

export function canMoveClock(role: Role): boolean {
  return SIM_CLOCK_ROLES.includes(role);
}

/** A day the clock may jump to: a real date inside the simulation's range. */
export function isSimDay(day: string, sim: { start: string; end: string }): boolean {
  return isRealDate(day) && day >= sim.start && day <= sim.end;
}
