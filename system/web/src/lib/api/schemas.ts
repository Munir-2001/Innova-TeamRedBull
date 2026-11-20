/** Zod mirror of the agent's admin API (`api/admin.py`): users, roles and supplier assignments. */
import { z } from "zod";

export const AssignedUser = z.object({
  id: z.number().int(),
  display_name: z.string(),
  email: z.string(),
  role: z.string(),
  scoped: z.boolean(),
  suppliers: z.array(z.string()),
  buyer_codes: z.array(z.string()),
});
export type AssignedUser = z.infer<typeof AssignedUser>;

export const Assignments = z.object({
  role_model: z.enum(["legacy", "v2"]),
  scoping: z.boolean(),
  users: z.array(AssignedUser),
  supplier_accounts: z.array(z.string()),
  buyer_codes: z.array(z.string()),
});
export type Assignments = z.infer<typeof Assignments>;
