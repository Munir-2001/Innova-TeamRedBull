import { STATES } from "@/lib/api/schemas";

export { STATE_META } from "@/lib/state";
/** Severity order used for sorting the state column (most urgent first). */
export const STATES_ORDER = [
  "overdue",
  "confirmed_late",
  "at_risk",
  "awaiting_confirmation",
  "ordered",
  "confirmed_on_time",
  "shipped",
  "received",
  "cancelled",
] as const satisfies readonly (typeof STATES)[number][];
