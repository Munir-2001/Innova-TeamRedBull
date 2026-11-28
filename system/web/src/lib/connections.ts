/**
 * Google's redirect back after the Gmail consent (GET /api/connections/gmail/callback). Not a
 * `uiRoute`: the browser arrives here by a top-level navigation and leaves with a redirect to
 * Settings, never with JSON. The checks of `uiRoute` are made here: an active admin
 * (`manage_users`), the `state` equal to this browser's http-only cookie (set by
 * `postGmailStart`), then the agent checks that the state belongs to this admin, unexpired and
 * single use, and trades the code. Nothing of Google's answer is logged.
 */
import "server-only";

import { timingSafeEqual } from "node:crypto";

import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { api } from "@/lib/api/client";
import { can } from "@/lib/roles";
import { getApiUser } from "@/lib/session";
import { GMAIL_CALLBACK_PATH, GMAIL_STATE_COOKIE } from "@/lib/ui-api";

export const CALLBACK_RESULTS = ["connected", "denied", "state", "error", "forbidden"] as const;
export type CallbackResult = (typeof CALLBACK_RESULTS)[number];

/** Same value, compared in constant time (the cookie and the query string). */
export function sameState(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return false;
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

/** Where the browser goes next: Settings with the outcome (the SPA reads `gmail=`). */
export function settingsUrl(request: Request, result: CallbackResult): URL {
  return new URL(`/ui#/settings?gmail=${result}`, request.url);
}

export async function gmailCallback(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const user = await getApiUser();
  if (!user) return NextResponse.redirect(new URL("/login", request.url), 303);
  const jar = await cookies();
  const expected = jar.get(GMAIL_STATE_COOKIE)?.value;
  jar.delete({ name: GMAIL_STATE_COOKIE, path: GMAIL_CALLBACK_PATH });
  const back = (result: CallbackResult) => NextResponse.redirect(settingsUrl(request, result), 303);
  if (!can(user, "manage_users")) return back("forbidden");
  if (url.searchParams.get("error")) return back("denied"); // the admin said no at Google
  const state = url.searchParams.get("state");
  const code = url.searchParams.get("code");
  if (!code || !state || !sameState(state, expected) || state.length > 200 || code.length > 2000) return back("state");
  try {
    await api.gmailCallback({ state, code });
  } catch {
    console.error("gmail-callback: refused"); // the code only; the agent logged its class
    return back("error");
  }
  return back("connected");
}
