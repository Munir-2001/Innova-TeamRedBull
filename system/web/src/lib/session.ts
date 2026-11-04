import "server-only";

import { redirect } from "next/navigation";
import { cache } from "react";

import { auth } from "@/auth";
import { fetchActiveUser, type VerifiedUser } from "@/lib/agent";
import { canAccess, type Capability, type Role } from "@/lib/roles";

export type CurrentUser = {
  id: string;
  name: string;
  email: string;
  role: Role;
  /** what the role may do (from the agent's permission table) */
  capabilities: readonly Capability[];
  /** limited to the suppliers assigned to the user (planner scoping on) */
  scoped: boolean;
};

/**
 * Data-access-layer guard: every page calls this; the proxy is only the first line.
 * The role comes fresh from the agent, not from the session token, so deactivation and
 * demotion take effect on the next request.
 */
function toCurrent(id: string, user: VerifiedUser): CurrentUser {
  return { id, name: user.display_name, email: user.email, role: user.role, capabilities: user.capabilities, scoped: user.scoped };
}

export const requireUser = cache(async (): Promise<CurrentUser> => {
  const session = await auth();
  const id = session?.user?.id;
  if (!id) redirect("/login");
  const user = await fetchActiveUser(id);
  if (!user) redirect("/session-ended");
  return toCurrent(id, user);
});

export async function requireAccess(pathname: string): Promise<CurrentUser> {
  const user = await requireUser();
  if (!canAccess(pathname, user.role)) redirect("/forbidden");
  return user;
}

/** For route handlers: the current active user, or null (caller answers 401). */
export const getApiUser = cache(async (): Promise<CurrentUser | null> => {
  const session = await auth();
  const id = session?.user?.id;
  if (!id) return null;
  const user = await fetchActiveUser(id);
  return user ? toCurrent(id, user) : null;
});
