/**
 * The JSON door of the SPA in system/ui (served at /ui/): every `/api/ui/*` route handler is one
 * `uiRoute(...)` around a function of this file. The browser never talks to the agent: the
 * internal token and the user id are added by `api` (server-side), the audit actor is built here
 * from the session, and an error leaves as a code, never as the agent's text (the lock message
 * names the data path).
 */
import "server-only";

import { z } from "zod";

import { AgentError, api } from "@/lib/api/client";
import { MODES, PLANNER_ACTIONS, type ArrivalMode } from "@/lib/api/events";
import { isRealDate, todayInRome } from "@/lib/asof";
import { DRAFT_USES } from "@/lib/drafts";
import { REASON_MAX, decisionError, isEventKey } from "@/lib/events";
import { LOCALES, LOCALE_COOKIE, isLocale, resolveLocale, type Locale } from "@/lib/i18n/config";
import { makeT } from "@/lib/i18n/translate";
import { getSimClock } from "@/lib/request-context";
import { can, type Capability } from "@/lib/roles";
import { getApiUser, type CurrentUser } from "@/lib/session";

/** Every error body is `{ error: <code> }` with this status; the SPA localises the code. */
export const UI_ERRORS = {
  bad_as_of: 400,
  bad_key: 400,
  bad_param: 400,
  bad_body: 400,
  bad_reason: 400,
  unauthorized: 401,
  forbidden: 403,
  not_found: 404,
  changed: 409,
  after_data: 422,
  refused: 422,
  agent_error: 502,
  data_unavailable: 503,
  timeout: 504,
} as const;
export type UiErrorCode = keyof typeof UI_ERRORS;

export class UiError extends Error {
  constructor(readonly code: UiErrorCode) {
    super(code);
    this.name = "UiError";
  }
}

type Method = "GET" | "POST";

/** The code for anything a handler threw. Unknown failures are `agent_error`, never a Next 500 page. */
export function errorCode(error: unknown, method: Method): UiErrorCode {
  if (error instanceof UiError) return error.code;
  if (error instanceof AgentError) {
    switch (error.status) {
      case 403:
        return "forbidden";
      case 404:
        return "not_found";
      case 409:
        return "changed";
      case 422: // on a read the day is the only input the agent can refuse; on a write it is the body
        return method === "GET" ? "after_data" : "refused";
      case 503:
        return "data_unavailable";
      default: // 401 = our internal token, 5xx: not the user's doing
        return "agent_error";
    }
  }
  if (error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError")) return "timeout";
  return "agent_error";
}

function json(body: unknown, status: number): Response {
  return Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

/**
 * CSRF check of a POST (server actions had it for free; the session cookie is SameSite=Lax):
 * `Origin` must be present and name this host. Behind a proxy the host is `X-Forwarded-Host`.
 */
export function sameOrigin(request: Request): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  if (!origin || !host) return false;
  let parsed: URL;
  try {
    parsed = new URL(origin);
  } catch {
    return false; // "null" (sandboxed frame) or garbage: not our page
  }
  const proto = request.headers.get("x-forwarded-proto") ?? new URL(request.url).protocol.replace(":", "");
  return parsed.host === host.split(",")[0].trim() && parsed.protocol === `${proto.split(",")[0].trim()}:`;
}

/** A form post needs no preflight from another site; JSON does. */
export function isJson(request: Request): boolean {
  return (request.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase() === "application/json";
}

type Ctx<P> = { user: CurrentUser; request: Request; url: URL; params: P };
type Options = { name: string; method?: Method; capability?: Capability };

/**
 * The one wrapper of every `/api/ui/*` handler: 401 without an active user (before any data
 * call: the agent checks capabilities only when it gets a user id), Origin and content type on
 * POST, the capability pre-check, `no-store`, and errors as codes. Logs the route name and the
 * code only.
 */
export function uiRoute<P = Record<string, never>>(options: Options, handler: (ctx: Ctx<P>) => Promise<unknown>) {
  const method = options.method ?? "GET";
  return async (request: Request, context: { params: Promise<P> }): Promise<Response> => {
    try {
      const user = await getApiUser();
      if (!user) throw new UiError("unauthorized");
      if (method === "POST" && !(sameOrigin(request) && isJson(request))) throw new UiError("forbidden");
      if (options.capability && !can(user, options.capability)) throw new UiError("forbidden");
      return json(await handler({ user, request, url: new URL(request.url), params: await context.params }), 200);
    } catch (error) {
      const code = errorCode(error, method);
      if (UI_ERRORS[code] >= 500) console.error(`ui-api ${options.name}: ${code}`);
      return json({ error: code }, UI_ERRORS[code]);
    }
  };
}

// ---------------------------------------------------------------- the day
const earlier = (a: string, b: string): string => (a < b ? a : b);

/** The last day a call may ask for: the simulated day in simulation mode, else the export date (never after today). */
export function maxAsOf(today: string, exportDate: string, simDay?: string): string {
  return simDay ?? earlier(today, exportDate);
}

/**
 * The day the SPA opens on, given once by `/api/ui/me` (never the browser clock): the simulated
 * day, else the agent's last day with items (an export's last complete day can be empty, and
 * Today would open on nothing), else the last complete day; never after the last complete day
 * or today. On the live export "today" is after the data, and the agent refuses it.
 */
export function defaultAsOf(today: string, exportDate: string, lastComplete?: string, simDay?: string, itemDay?: string | null): string {
  const complete = lastComplete ?? exportDate;
  return simDay ?? earlier(today, earlier(complete, itemDay ?? complete));
}

/** `as_of` is required on every data call: no fallback to today. */
export function uiAsOf(raw: string | null, max: string): string {
  if (raw === null || !isRealDate(raw)) throw new UiError("bad_as_of");
  if (raw > max) throw new UiError("after_data");
  return raw;
}

async function dataDays() {
  const [meta, sim] = await Promise.all([api.eventsMeta(), getSimClock()]);
  const today = todayInRome();
  return { meta, sim, max: maxAsOf(today, meta.export_date, sim?.day), fallback: defaultAsOf(today, meta.export_date, meta.last_complete_day, sim?.day, meta.last_day_with_items) };
}

// ---------------------------------------------------------------- params
function modeOf(url: URL): ArrivalMode {
  const raw = url.searchParams.get("mode");
  if (raw === null) return "announced";
  if (!(MODES as readonly string[]).includes(raw)) throw new UiError("bad_param");
  return raw as ArrivalMode;
}

function keyOf(params: { key: string }): string {
  if (!isEventKey(params.key)) throw new UiError("bad_key");
  return params.key;
}

const COOKIE = new RegExp(`(?:^|;\\s*)${LOCALE_COOKIE}=([^;]*)`);

function cookieLocale(request: Request): Locale {
  return resolveLocale(COOKIE.exec(request.headers.get("cookie") ?? "")?.[1]);
}

async function asOfOf(url: URL): Promise<string> {
  return uiAsOf(url.searchParams.get("as_of"), (await dataDays()).max);
}

async function bodyOf<T extends z.ZodType>(request: Request, schema: T): Promise<z.infer<T>> {
  let raw: unknown;
  try {
    raw = await request.json();
  } catch {
    throw new UiError("bad_body");
  }
  const parsed = schema.safeParse(raw);
  if (!parsed.success) throw new UiError("bad_body");
  return parsed.data;
}

// ---------------------------------------------------------------- bodies
/** Strict: an unknown key (an `actor` above all) is a 400, so client JSON is never spread into the agent body. */
export const DecisionBody = z.strictObject({
  planner_action: z.enum(PLANNER_ACTIONS),
  event_key: z.string().min(1).max(200),
  reason: z.string().max(REASON_MAX).default(""),
});
export type DecisionBody = z.infer<typeof DecisionBody>;

export const DraftUseBody = z.strictObject({
  kind: z.enum(DRAFT_USES),
  language: z.enum(LOCALES),
  event_key: z.string().min(1).max(200),
});
export type DraftUseBody = z.infer<typeof DraftUseBody>;

const EN = makeT("en");

/** The agent's decision body, field by field; the actor is the signed-in user. */
export function decisionAgentBody(user: Pick<CurrentUser, "email">, body: DecisionBody) {
  if (decisionError(body.planner_action, body.reason, EN) !== null) throw new UiError("bad_reason");
  return { planner_action: body.planner_action, event_key: body.event_key, reason: body.reason.trim(), actor: user.email };
}

export function draftUseAgentBody(user: Pick<CurrentUser, "email">, body: DraftUseBody) {
  return { kind: body.kind, language: body.language, event_key: body.event_key, actor: user.email };
}

// ---------------------------------------------------------------- handlers
type KeyParams = { key: string };

/** Who is signed in, what they may do, the UI language and the day to open on. */
export async function getMe({ user, request }: Ctx<Record<string, never>>) {
  const { meta, sim, max, fallback } = await dataDays();
  return {
    name: user.name,
    role: user.role,
    capabilities: user.capabilities,
    scoped: user.scoped,
    locale: cookieLocale(request),
    default_as_of: fallback,
    max_as_of: max,
    export_date: meta.export_date,
    last_complete_day: meta.last_complete_day ?? null,
    synthetic: meta.synthetic,
    sim: sim ? { id: sim.sim_id, day: sim.day } : null,
  };
}

/** The day's announced and predicted items (engine output), by priority. */
export async function getEvents({ url }: Ctx<Record<string, never>>) {
  const mode = modeOf(url);
  return api.events(await asOfOf(url), mode, "all");
}

export async function getEvent({ url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  return api.event(await asOfOf(url), key, mode);
}

export async function getEventLinks({ url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  return api.eventLinks(await asOfOf(url), key, mode);
}

export async function getEventDecisions({ url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  return api.eventDecisions(await asOfOf(url), key);
}

/** One append-only audit row; nothing is sent and no ERP date is written. */
export async function postEventDecision({ user, request, url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  const body = decisionAgentBody(user, await bodyOf(request, DecisionBody));
  return api.eventDecide(await asOfOf(url), key, mode, body);
}

/**
 * The supplier draft. Not a free read: the agent runs the email agent and appends an agent
 * audit row on every call, so the SPA asks only on the planner's click.
 */
export async function getEventDraft({ request, url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  const raw = url.searchParams.get("lang");
  if (raw !== null && !isLocale(raw)) throw new UiError("bad_param");
  return api.eventDraft(await asOfOf(url), key, mode, raw ?? cookieLocale(request));
}

/** One audit row per copy / open of the draft: the kind and the language, never the text. */
export async function postEventDraftUse({ user, request, url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  const body = draftUseAgentBody(user, await bodyOf(request, DraftUseBody));
  return api.eventDraftUse(await asOfOf(url), key, mode, body);
}
