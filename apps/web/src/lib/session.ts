import "server-only";

import { redirect } from "next/navigation";
import { cache } from "react";

import { auth } from "@/auth";
import { fetchActiveUser } from "@/lib/agent";
import { canAccess, type Role } from "@/lib/roles";

export type CurrentUser = { id: string; name: string; email: string; role: Role };

/**
 * Data-access-layer guard: every page calls this; the proxy is only the first line.
 * The role comes fresh from the agent, not from the session token, so deactivation and
 * demotion take effect on the next request.
 */
export const requireUser = cache(async (): Promise<CurrentUser> => {
  const session = await auth();
  const id = session?.user?.id;
  if (!id) redirect("/login");
  const user = await fetchActiveUser(id);
  if (!user) redirect("/session-ended");
  return { id, name: user.display_name, email: user.email, role: user.role };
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
  return user ? { id, name: user.display_name, email: user.email, role: user.role } : null;
});
