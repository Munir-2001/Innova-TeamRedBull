/**
 * The JSON door of the SPA in system/ui (served at /ui/): every `/api/ui/*` route handler is one
 * `uiRoute(...)` around a function of this file. The browser never talks to the agent: the
 * internal token and the user id are added by `api` (server-side), the audit actor is built here
 * from the session, and an error leaves as a code, never as the agent's text (the lock message
 * names the data path).
 */
import "server-only";

import { cookies } from "next/headers";
import { z } from "zod";

import { signOut } from "@/auth";
import { AgentError, api } from "@/lib/api/client";
import { MODES, PLANNER_ACTIONS, REPLY_USES, WhatIfInput, type ArrivalMode, type ConfirmationAction } from "@/lib/api/events";
import { isRealDate, todayInRome } from "@/lib/asof";
import { DRAFT_USES } from "@/lib/drafts";
import { REASON_MAX, decisionError, isEventKey } from "@/lib/events";
import { LOCALES, LOCALE_COOKIE, isLocale, resolveLocale, type Locale } from "@/lib/i18n/config";
import { makeT } from "@/lib/i18n/translate";
import { getSimClock } from "@/lib/request-context";
import { can, type Capability, type Role } from "@/lib/roles";
import { canMoveClock, isSimDay } from "@/lib/sim";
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

// ---------------------------------------------------------------- screens by role
/** The screens of the app (system/ui). Each `/api/ui/*` data route belongs to one. */
export const SCREENS = ["today", "orders", "event", "suppliers", "confirmations", "customers", "settings"] as const;
export type Screen = (typeof SCREENS)[number];

/**
 * What a role may open, decided here and enforced on every data route (the SPA only hides what
 * this denies): sales reads Customer deliveries and nothing else; the planner roles (and the
 * legacy read-only controller) get Today, Orders at risk, the event detail, Supplier analysis
 * and the Confirmations list, plus Customer
 * deliveries with `view_customers`; Settings needs `manage_users` (admin).
 */
export function screensFor(user: { role: Role; capabilities: readonly string[] }): Screen[] {
  const customers = can(user, "view_customers");
  if (user.role === "sales") return customers ? ["customers"] : [];
  const screens: Screen[] = ["today", "orders", "event", "suppliers", "confirmations"];
  if (customers) screens.push("customers");
  if (can(user, "manage_users")) screens.push("settings");
  return screens;
}

type Ctx<P> = { user: CurrentUser; request: Request; url: URL; params: P };
type Options = { name: string; method?: Method; capability?: Capability; screen?: Screen };

/**
 * The one wrapper of every `/api/ui/*` handler: 401 without an active user (before any data
 * call: the agent checks capabilities only when it gets a user id), Origin and content type on
 * POST, the capability and screen pre-checks, `no-store`, and errors as codes. Logs the route
 * name and the code only.
 */
export function uiRoute<P = Record<string, never>>(options: Options, handler: (ctx: Ctx<P>) => Promise<unknown>) {
  const method = options.method ?? "GET";
  return async (request: Request, context: { params: Promise<P> }): Promise<Response> => {
    try {
      const user = await getApiUser();
      if (!user) throw new UiError("unauthorized");
      if (method === "POST" && !(sameOrigin(request) && isJson(request))) throw new UiError("forbidden");
      if (options.capability && !can(user, options.capability)) throw new UiError("forbidden");
      if (options.screen && !screensFor(user).includes(options.screen)) throw new UiError("forbidden");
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

export const ReplyUseBody = z.strictObject({
  kind: z.enum(REPLY_USES),
  language: z.enum(LOCALES),
});
export type ReplyUseBody = z.infer<typeof ReplyUseBody>;

/** Record / undo / ignore a confirmation: an optional reason (required by the agent for a document to check). */
export const ConfirmationActionBody = z.strictObject({
  reason: z.string().trim().max(REASON_MAX).optional(),
});
export type ConfirmationActionBody = z.infer<typeof ConfirmationActionBody>;

export const ASSISTANT_QUESTION_MAX = 500;

export const AssistantBody = z.strictObject({
  question: z.string().trim().min(1).max(ASSISTANT_QUESTION_MAX),
  what_if: WhatIfInput.strict().optional(),
  lang: z.enum(LOCALES).optional(),
});
export type AssistantBody = z.infer<typeof AssistantBody>;

export const SimClockBody = z.strictObject({ day: z.string() });

/** Every role of both models; the agent accepts only those of the running model (422 otherwise). */
export const ROLE_NAMES = ["buyer", "mrp_controller", "sales", "admin", "planner", "controller"] as const;
export const RoleBody = z.strictObject({ role: z.enum(ROLE_NAMES) });

const SUPPLIER = /^\d{8}$/;
const BUYER_CODE = /^[A-Za-z0-9]{1,20}$/;
/** As the agent's limits (`api/admin.py`): an entry that does not fit is a 400, never dropped. */
export const AssignmentBody = z.strictObject({
  suppliers: z.array(z.string().regex(SUPPLIER)).max(5000),
  buyer_codes: z.array(z.string().regex(BUYER_CODE)).max(200),
});

const HHMM = /^([01]\d|2[0-3]):[0-5]\d(:00)?$/;
const time = z.string().regex(HHMM).nullable();
/** The ERP connection's settings; `password` is write-only (absent or empty = keep the saved one). */
export const ErpBody = z.strictObject({
  engine: z.enum(["mssql", "postgresql"]),
  host: z.string().trim().max(253),
  port: z.number().int().min(1).max(65535).nullable(),
  database: z.string().trim().max(128),
  username: z.string().trim().max(128),
  tls: z.boolean(),
  readonly_login: z.boolean(),
  output_dir: z.string().trim().max(1024),
  schedule: z.strictObject({ enabled: z.boolean(), hourly_from: time, hourly_to: time, daily_at: time }),
  password: z.string().max(512).optional(),
});
export type ErpBody = z.infer<typeof ErpBody>;

/** The Google OAuth client; `client_secret` is write-only. */
export const GmailBody = z.strictObject({
  client_id: z.string().trim().max(200),
  redirect_uri: z.string().trim().max(500),
  client_secret: z.string().max(512).optional(),
});

/** The http-only cookie that binds a Gmail consent's `state` to this browser (see lib/connections.ts). */
export const GMAIL_STATE_COOKIE = "innova_gmail_state";
export const GMAIL_CALLBACK_PATH = "/api/connections/gmail/callback";

const EN = makeT("en");

/** The agent's decision body, field by field; the actor is the signed-in user. */
export function decisionAgentBody(user: Pick<CurrentUser, "email">, body: DecisionBody) {
  if (decisionError(body.planner_action, body.reason, EN) !== null) throw new UiError("bad_reason");
  return { planner_action: body.planner_action, event_key: body.event_key, reason: body.reason.trim(), actor: user.email };
}

export function assistantAgentBody(user: Pick<CurrentUser, "email">, body: AssistantBody, fallback: Locale) {
  return { question: body.question, ...(body.what_if ? { what_if: body.what_if } : {}), lang: body.lang ?? fallback, actor: user.email };
}

export function draftUseAgentBody(user: Pick<CurrentUser, "email">, body: DraftUseBody) {
  return { kind: body.kind, language: body.language, event_key: body.event_key, actor: user.email };
}

// ---------------------------------------------------------------- handlers
type KeyParams = { key: string };

/** Who is signed in, what they may do, the UI language and the day to open on. */
/** The agent has no data package yet (fresh install, before the first ERP export): its 503. */
function noPackage(error: unknown): boolean {
  return error instanceof AgentError && error.status === 503;
}

export async function getMe({ user, request }: Ctx<Record<string, never>>) {
  const base = {
    name: user.name,
    role: user.role,
    capabilities: user.capabilities,
    screens: screensFor(user),
    scoped: user.scoped,
    locale: cookieLocale(request),
  };
  let days: Awaited<ReturnType<typeof dataDays>>;
  try {
    days = await dataDays();
  } catch (error) {
    // without a package the app still opens, so an admin can reach Settings > Connections and run
    // the first export; every other failure stays an error
    if (!noPackage(error)) throw error;
    return {
      ...base,
      data_available: false as const,
      can_move_clock: false,
      default_as_of: null,
      max_as_of: null,
      export_date: null,
      last_complete_day: null,
      synthetic: false,
      sim: null,
      show_email_text: false,
      mode: "live" as const,
      live: null,
    };
  }
  const { meta, sim, max, fallback } = days;
  return {
    ...base,
    data_available: true as const,
    can_move_clock: sim !== null && canMoveClock(user.role),
    default_as_of: fallback,
    max_as_of: max,
    export_date: meta.export_date,
    last_complete_day: meta.last_complete_day ?? null,
    synthetic: meta.synthetic,
    sim: sim ? { id: sim.sim_id, day: sim.day } : null,
    show_email_text: meta.show_email_text === true,
    mode: meta.mode ?? "replay",
    live: meta.live ?? null,
  };
}

/**
 * Whether the day's engine run is ready (`ready` / `computing` / `failed`). The SPA polls it before
 * a day's data calls and shows "Computing this day…" meanwhile, instead of a 10 s timeout (#51).
 */
export async function getDayStatus({ url }: Ctx<Record<string, never>>) {
  const mode = modeOf(url);
  return api.dayStatus(await asOfOf(url), mode);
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

/** The email's text, only while SHOW_EMAIL_TEXT is on (else the agent's 404 becomes `not_found`). */
export async function getEventEmailText({ url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  return api.eventEmailText(await asOfOf(url), key, mode);
}

/** Cyberplan's proposal per production order of the event, beside our estimate (never mixed). */
export async function getEventMrp({ url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  return api.eventMrp(await asOfOf(url), key, mode);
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

/** Ask the assistant about one item: rule-based answers from the engine's tools (or the model
 * loop the agent runs, provider behind its interface). Read-only; the agent appends one
 * `agent_run` audit row (names and counts, never the question or the answer). */
export async function postEventAssistant({ user, request, url, params }: Ctx<KeyParams>) {
  const key = keyOf(params);
  const mode = modeOf(url);
  const body = assistantAgentBody(user, await bodyOf(request, AssistantBody), cookieLocale(request));
  return api.eventAssistant(await asOfOf(url), key, mode, body);
}

/** The latest planner action per decided item of the day: Supplier follow-up's to do / waiting / resolved. */
export async function getDayDecisions({ url }: Ctx<Record<string, never>>) {
  const mode = modeOf(url);
  return api.dayDecisions(await asOfOf(url), mode);
}

/** Supplier analysis: per supplier account, what was known at as_of (scoped by the agent). */
export async function getSuppliers({ url }: Ctx<Record<string, never>>) {
  return api.suppliers(await asOfOf(url));
}

/** The Confirmations list: each confirmation checked against its PO by the nightly (scoped by the agent). */
export async function getConfirmations({ url }: Ctx<Record<string, never>>) {
  return api.confirmations(await asOfOf(url));
}

/** The mail listener's arrivals of the day (email ids and times only), for the "New" marks. */
export async function getArrivals({ url }: Ctx<Record<string, never>>) {
  return api.arrivals(await asOfOf(url));
}

/** A listed confirmation's id: the mail store's email id, `:`, the document number. */
export function isConfirmationId(id: string): boolean {
  return /^[A-Za-z0-9_.-]{1,80}:-?\d{1,4}$/.test(id);
}

type IdParams = { id: string };

function confirmationIdOf(params: IdParams): string {
  if (!isConfirmationId(params.id)) throw new UiError("bad_key");
  return params.id;
}

/**
 * The suggested reply of one confirmation: the reply plan and its draft. Not a free read: the
 * agent runs the Email agent and appends an audit row, so the SPA asks only on the planner's
 * click. Without `lang` the agent writes in the supplier's language.
 */
export async function getConfirmationReply({ url, params }: Ctx<IdParams>) {
  const id = confirmationIdOf(params);
  const raw = url.searchParams.get("lang");
  if (raw !== null && !isLocale(raw)) throw new UiError("bad_param");
  return api.confirmationReply(await asOfOf(url), id, raw ?? undefined);
}

/** One audit row per copy / open / "mark as sent" of the reply: the kind and the language, never the text. */
export async function postConfirmationReplyUse({ user, request, url, params }: Ctx<IdParams>) {
  const id = confirmationIdOf(params);
  const body = await bodyOf(request, ReplyUseBody);
  return api.confirmationReplyUse(await asOfOf(url), id, { kind: body.kind, language: body.language, actor: user.email });
}

/**
 * The planner's record / undo / ignore on a confirmation (30 Nov 2026): the agent writes our
 * `confirmed_promise` table and one audit row (names and counts); nothing is sent, nothing goes
 * to the ERP. The actor is the session's user; a refusal arrives as `changed` (409) or `refused` (422).
 */
export function postConfirmationAction(action: ConfirmationAction) {
  return async ({ user, request, url, params }: Ctx<IdParams>) => {
    const id = confirmationIdOf(params);
    const body = await bodyOf(request, ConfirmationActionBody);
    return api.confirmationAction(await asOfOf(url), id, action, { actor: user.email, ...(body.reason ? { reason: body.reason } : {}) });
  };
}

/** Customer deliveries at risk: the day's engine links grouped by customer line (B6). */
export async function getCustomers({ url }: Ctx<Record<string, never>>) {
  const mode = modeOf(url);
  return api.customerImpact(await asOfOf(url), mode);
}

/** The simulation's range, status and per-day counts, with its clock; `{enabled:false}` when off. */
export async function getSim() {
  const [info, clock] = await Promise.all([api.sim(), getSimClock()]);
  if (!info.enabled || !clock) return { enabled: false as const };
  return { ...info, day: clock.day };
}

/** Move the simulated day (admin, mrp_controller): one appended audit row by the signed-in user. */
export async function postSimClock({ user, request }: Ctx<Record<string, never>>) {
  if (!canMoveClock(user.role)) throw new UiError("forbidden");
  const { day } = await bodyOf(request, SimClockBody);
  const clock = await getSimClock();
  if (!clock) throw new UiError("not_found");
  if (!isSimDay(day, clock)) throw new UiError("bad_body");
  return api.setSimClock(day, user.email);
}

/** Users, their roles and supplier assignments (admin; the agent checks `manage_users` again). */
export async function getAdminUsers() {
  return api.assignments();
}

/** Replace one user's supplier accounts and buyer codes; the agent writes one audit row. */
export async function postAdminAssignment({ request, params }: Ctx<{ id: string }>) {
  if (!/^\d{1,12}$/.test(params.id)) throw new UiError("bad_param");
  const body = await bodyOf(request, AssignmentBody);
  return api.setAssignments(Number(params.id), { suppliers: [...new Set(body.suppliers)], buyer_codes: [...new Set(body.buyer_codes)] });
}

/** Change one user's role (admin); the agent refuses the caller's own role and writes one audit row. */
export async function postAdminRole({ request, params }: Ctx<{ id: string }>) {
  if (!/^\d{1,12}$/.test(params.id)) throw new UiError("bad_param");
  const { role } = await bodyOf(request, RoleBody);
  return api.setRole(Number(params.id), role);
}

// ---------------------------------------------------------------- connections (admin)
/** The ERP database and Gmail connections: settings and states, secrets only as `*_saved` flags. */
export async function getConnections() {
  return api.connections();
}

/** Save the ERP settings; an empty password keeps the saved one (the agent never returns it). */
export async function postErp({ request }: Ctx<Record<string, never>>) {
  const { password, ...settings } = await bodyOf(request, ErpBody);
  return api.saveErp(password ? { ...settings, password } : settings);
}

/** Connect to the ERP with a short timeout, read-only, `SELECT 1`; the answer is ok or an error class. */
export async function postErpTest() {
  return api.testErp();
}

/** Queue one export run (the agent runs it in the background; 409 = one is already running). */
export async function postErpExport() {
  return api.exportErp();
}

export async function postGmail({ request }: Ctx<Record<string, never>>) {
  const { client_secret, ...settings } = await bodyOf(request, GmailBody);
  return api.saveGmail(client_secret ? { ...settings, client_secret } : settings);
}

/**
 * Start Google's consent: the agent stores the state for this admin; the state goes into an
 * http-only cookie scoped to the callback path, and the browser gets only Google's URL.
 */
export async function postGmailStart({ request }: Ctx<Record<string, never>>) {
  const { auth_url, state } = await api.startGmail();
  const proto = request.headers.get("x-forwarded-proto") ?? new URL(request.url).protocol.replace(":", "");
  (await cookies()).set(GMAIL_STATE_COOKIE, state, {
    httpOnly: true,
    sameSite: "lax", // sent on Google's top-level redirect back
    secure: proto.split(",")[0].trim() === "https",
    path: GMAIL_CALLBACK_PATH,
    maxAge: 600,
  });
  return { auth_url };
}

/** Revoke the Gmail grant at Google and delete the refresh token. */
export async function postGmailDisconnect() {
  return api.disconnectGmail();
}

/** Ends the session (the Auth.js cookie); the SPA then opens the login page. */
export async function postSignOut() {
  await signOut({ redirect: false });
  return { ok: true };
}
