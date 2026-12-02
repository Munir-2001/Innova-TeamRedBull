/**
 * The Auth.js callbacks' rules (src/auth.ts), kept here so they are unit-tested: who may sign in,
 * and what the session token carries. Both sign-in methods end in the same token: our users.id as
 * `sub` and the role, so every guard, the scoping and the audit actor work the same.
 */
import { isRole, type Role } from "@/lib/roles";

type UserLike = { role?: Role; appUserId?: string };
type AccountLike = { provider?: string } | null | undefined;
type TokenLike = { sub?: string; role?: unknown; [key: string]: unknown };

/** Google proves the person; only an active account the admin created gets in. */
export function signInAllowed(user: UserLike, account: AccountLike): boolean {
  if (account?.provider === "google") return Boolean(user.appUserId && isRole(user.role));
  return true;
}

/** The token after a sign-in (`user` set) or unchanged on later calls. */
export function tokenAfterSignIn<T extends TokenLike>(token: T, user: UserLike | undefined, account: AccountLike): T {
  if (!user) return token;
  // the session's user id must be ours (fetchActiveUser, audit actor), not Auth.js's random one
  const sub = account?.provider === "google" ? user.appUserId : token.sub;
  return isRole(user.role) ? { ...token, sub, role: user.role } : token;
}
