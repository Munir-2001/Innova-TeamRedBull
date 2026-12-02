/**
 * "Sign in with Google": the rules, kept apart from Auth.js so they are unit-tested.
 *
 * Google proves who the person is; it never decides who may use the app. Only an ACTIVE account
 * the admin created in Settings > Users signs in, matched on Google's verified email (the agent
 * checks it and audits the login). Off unless a client is configured: AUTH_GOOGLE_ID and
 * AUTH_GOOGLE_SECRET, or AUTH_GOOGLE_CLIENT_FILE = the OAuth client's "Download JSON" file.
 */
import { readFileSync } from "node:fs";

import type { Role } from "@/lib/roles";

export type GoogleSignInConfig = {
  enabled: boolean;
  clientId: string;
  clientSecret: string;
  /** lower-case domains; empty = any domain (the account must still exist in the app) */
  allowedDomains: string[];
  /** why the client file was not used (logged once; never holds a value from the file) */
  problem: string | null;
};

type Env = Record<string, string | undefined>;
type ReadFile = (path: string) => string;

const readText: ReadFile = (path) => readFileSync(path, "utf8");

/**
 * The client of Google's "Download JSON" for a **Web application** client:
 * `{"web": {"client_id": ..., "client_secret": ..., ...}}`. Any other shape (a desktop
 * "installed" client, a service-account key, a broken file) is refused with a reason that names
 * the problem, never a value of the file.
 */
export function clientFromFile(path: string, read: ReadFile = readText): { clientId: string; clientSecret: string } | { problem: string } {
  let text: string;
  try {
    text = read(path);
  } catch (error) {
    const code = typeof error === "object" && error && "code" in error ? String((error as { code: unknown }).code) : "unreadable";
    return { problem: code === "ENOENT" ? "client file not found" : `client file unreadable (${code})` };
  }
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return { problem: "client file is not valid JSON" };
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) return { problem: "client file is not a JSON object" };
  const keys = Object.keys(data);
  const web = (data as Record<string, unknown>).web;
  if (typeof web !== "object" || web === null) {
    const kind = keys.includes("installed") ? "a Desktop/installed client" : keys.includes("type") ? "not an OAuth client (a key file?)" : "no \"web\" client";
    return { problem: `client file is ${kind}: create a Web application client and download its JSON` };
  }
  const { client_id: id, client_secret: secret } = web as Record<string, unknown>;
  if (typeof id !== "string" || id.trim() === "" || typeof secret !== "string" || secret.trim() === "") {
    return { problem: "client file has no web.client_id / web.client_secret" };
  }
  return { clientId: id.trim(), clientSecret: secret.trim() };
}

/** Env id + secret win when both are set; else the client file, when named. */
export function googleSignInConfig(env: Env = process.env, read: ReadFile = readText): GoogleSignInConfig {
  const allowedDomains = (env.AUTH_GOOGLE_ALLOWED_DOMAINS ?? "")
    .split(",")
    .map((d) => d.trim().toLowerCase().replace(/^@/, ""))
    .filter(Boolean);
  const off = { enabled: false, clientId: "", clientSecret: "", allowedDomains };
  const clientId = (env.AUTH_GOOGLE_ID ?? "").trim();
  const clientSecret = (env.AUTH_GOOGLE_SECRET ?? "").trim();
  if (clientId !== "" && clientSecret !== "") return { enabled: true, clientId, clientSecret, allowedDomains, problem: null };
  const file = (env.AUTH_GOOGLE_CLIENT_FILE ?? "").trim();
  if (file === "") return { ...off, problem: null };
  const client = clientFromFile(file, read);
  if ("problem" in client) return { ...off, problem: client.problem };
  return { enabled: true, ...client, allowedDomains, problem: null };
}

let cached: { key: string; config: GoogleSignInConfig } | null = null;

/**
 * The server's configuration, read once per setting (so a dropped-in file needs a restart of the
 * web app) with one warning line when the client file cannot be used. The password login is never
 * affected: Google is simply off.
 */
export function serverGoogleConfig(env: Env = process.env): GoogleSignInConfig {
  const key = [env.AUTH_GOOGLE_ID, env.AUTH_GOOGLE_SECRET, env.AUTH_GOOGLE_CLIENT_FILE, env.AUTH_GOOGLE_ALLOWED_DOMAINS].join("\u0000");
  if (cached?.key !== key) {
    const config = googleSignInConfig(env);
    if (config.problem) console.warn(`Sign in with Google is off: ${config.problem} (AUTH_GOOGLE_CLIENT_FILE)`);
    cached = { key, config };
  }
  return cached.config;
}

/** The part of Google's ID-token profile the rules read. */
export type GoogleProfileLike = {
  sub?: unknown;
  email?: unknown;
  email_verified?: unknown;
  hd?: unknown;
  name?: unknown;
};

/**
 * The email to look up, or null when Google has not verified it or it is outside the allowed
 * domains. With allowed domains set, Google's `hd` (Workspace domain) must match too, so a
 * personal Gmail account that merely carries a company address elsewhere is refused.
 */
export function allowedGoogleEmail(profile: GoogleProfileLike, allowedDomains: readonly string[]): string | null {
  if (profile.email_verified !== true || typeof profile.email !== "string") return null;
  const email = profile.email.trim().toLowerCase();
  const at = email.lastIndexOf("@");
  if (at < 1 || at === email.length - 1) return null;
  if (allowedDomains.length > 0) {
    const domain = email.slice(at + 1);
    const hd = typeof profile.hd === "string" ? profile.hd.trim().toLowerCase() : "";
    if (!allowedDomains.includes(domain) || !allowedDomains.includes(hd)) return null;
  }
  return email;
}

/** What the Google provider's `profile()` hands Auth.js: the app account when one matched. */
export type GoogleAppUser = {
  id: string; // Google's subject; Auth.js keeps it only as the provider account id
  email: string | null;
  name: string | null;
  appUserId?: string; // our users.id: becomes the session's user id
  role?: Role;
};

type VerifiedLike = { id: number; email: string; display_name: string; role: Role };

/**
 * Map a Google profile to the app account. A refusal is a user without `appUserId`, which the
 * `signIn` callback turns into the generic "access denied" (never a hint whether the account
 * exists). The agent is asked only for verified, allowed emails.
 */
export async function googleAppUser(
  profile: GoogleProfileLike,
  allowedDomains: readonly string[],
  verify: (email: string) => Promise<VerifiedLike | null>,
): Promise<GoogleAppUser> {
  const base: GoogleAppUser = {
    id: typeof profile.sub === "string" ? profile.sub : "",
    email: typeof profile.email === "string" ? profile.email.trim().toLowerCase() : null,
    name: typeof profile.name === "string" ? profile.name : null,
  };
  const email = allowedGoogleEmail(profile, allowedDomains);
  if (email === null) return base;
  const user = await verify(email);
  if (user === null) return base;
  return { ...base, email: user.email, name: user.display_name, appUserId: String(user.id), role: user.role };
}
