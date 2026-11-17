/** Zod mirror of docs/reference/ui-api-contract.md "Simulation mode (17 Nov 2026, #51, #54)". */
import { z } from "zod";

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);

export const SimDay = z.object({
  day: isoDate,
  emails: z.number().int(),
  events: z.number().int(),
  announced: z.number().int(),
  predicted: z.number().int(),
  high: z.number().int(),
  medium: z.number().int(),
  low: z.number().int(),
  link_by_hand: z.number().int(),
});
export type SimDay = z.infer<typeof SimDay>;

export const SimInfo = z.discriminatedUnion("enabled", [
  z.object({ enabled: z.literal(false) }),
  z.object({
    enabled: z.literal(true),
    sim_id: z.string(),
    start: isoDate,
    end: isoDate,
    status: z.string(),
    source: z.string(),
    days_total: z.number().int(),
    days_done: z.number().int(),
    days: z.array(SimDay),
  }),
]);
export type SimInfo = z.infer<typeof SimInfo>;

export const SimClock = z.discriminatedUnion("enabled", [
  z.object({ enabled: z.literal(false) }),
  z.object({
    enabled: z.literal(true),
    sim_id: z.string(),
    start: isoDate,
    end: isoDate,
    /** the simulated day: the latest clock row of the audit log, else `start` */
    day: isoDate,
    entry_id: z.number().int().optional(),
    set_at: z.string().optional(),
  }),
]);
export type SimClock = z.infer<typeof SimClock>;
export type EnabledSimClock = Extract<SimClock, { enabled: true }>;
