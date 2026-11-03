import "server-only";

import { auth } from "@/auth";

/**
 * `X-User-Id` of the signed-in user (from the signed session token), sent to the agent next to
 * the internal token: the agent checks the user's capabilities and applies planner scoping
 * (PLANNER_SCOPING=on). Empty outside a session (sign-in itself).
 */
export async function userHeader(): Promise<Record<string, string>> {
  const session = await auth();
  const id = session?.user?.id;
  return id && /^\d{1,12}$/.test(id) ? { "X-User-Id": id } : {};
}
