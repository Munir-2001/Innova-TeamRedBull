import "server-only";

import { z } from "zod";

import { agentConfig } from "@/lib/api/config";
import { CAPABILITIES, ROLES } from "@/lib/roles";

const VerifiedUser = z.object({
  id: z.number().int(),
  email: z.string(),
  display_name: z.string(),
  role: z.enum(ROLES),
  // the agent's permission table (innova_agent/roles.py); unknown capabilities are dropped
  capabilities: z.array(z.string()).transform((list) => list.filter((c): c is (typeof CAPABILITIES)[number] => (CAPABILITIES as readonly string[]).includes(c))),
  scoped: z.boolean().default(false),
});
export type VerifiedUser = z.infer<typeof VerifiedUser>;

export const Credentials = z.object({
  email: z.string().trim().min(3).max(320),
  password: z.string().min(1).max(1024),
});

const AGENT_TIMEOUT_MS = 5000;


/**
 * Ask the agent service to check credentials. Returns null for wrong credentials or
 * throttling; throws only when the agent is misconfigured or unreachable.
 */
export async function verifyCredentials(input: unknown): Promise<VerifiedUser | null> {
  const parsed = Credentials.safeParse(input);
  if (!parsed.success) return null;
  const { baseUrl, token } = agentConfig();
  const response = await fetch(`${baseUrl}/auth/verify`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Internal-Token": token },
    body: JSON.stringify(parsed.data),
    cache: "no-store",
    signal: AbortSignal.timeout(AGENT_TIMEOUT_MS),
  });
  if (response.status === 401 || response.status === 429 || response.status === 422) {
    return null;
  }
  if (!response.ok) {
    throw new Error(`agent /auth/verify failed with status ${response.status}`);
  }
  return VerifiedUser.parse(await response.json());
}

/**
 * Map an email Google has already verified to an ACTIVE account the admin created. Returns
 * null when there is none (the agent never creates one); throws only when the agent is
 * misconfigured or unreachable.
 */
export async function verifyGoogleUser(email: string): Promise<VerifiedUser | null> {
  const parsed = z.string().trim().min(3).max(320).safeParse(email);
  if (!parsed.success) return null;
  const { baseUrl, token } = agentConfig();
  const response = await fetch(`${baseUrl}/auth/verify-google-user`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Internal-Token": token },
    body: JSON.stringify({ email: parsed.data }),
    cache: "no-store",
    signal: AbortSignal.timeout(AGENT_TIMEOUT_MS),
  });
  if (response.status === 401 || response.status === 422) return null;
  if (!response.ok) {
    throw new Error(`agent /auth/verify-google-user failed with status ${response.status}`);
  }
  return VerifiedUser.parse(await response.json());
}

/**
 * Current role of an active user, or null if the user is gone or deactivated. Called on
 * every page so role changes apply immediately rather than when the 8 h token expires.
 */
export async function fetchActiveUser(userId: string): Promise<VerifiedUser | null> {
  if (!/^\d+$/.test(userId)) return null;
  const { baseUrl, token } = agentConfig();
  const response = await fetch(`${baseUrl}/auth/users/${userId}`, {
    headers: { "X-Internal-Token": token },
    cache: "no-store",
    signal: AbortSignal.timeout(AGENT_TIMEOUT_MS),
  });
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new Error(`agent /auth/users failed with status ${response.status}`);
  }
  return VerifiedUser.parse(await response.json());
}
