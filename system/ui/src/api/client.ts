/**
 * The only place that talks to the server: same-origin calls to the web app's /api/ui/* (the
 * session cookie goes along; no token lives here). Every data call carries the day (`as_of`),
 * and a failure becomes a code the pages can localise.
 *
 * Two layers: `api` is the engine's routes as they answer (types in ./engine.ts); the functions
 * at the end are Iadi's client (her `listCases`, `getRisk`, `listSuppliers`, ...) built on them
 * through ./adapt.ts, so her pages render the engine's output in her types (./types.ts).
 */
import { casesFrom, riskFrom, suppliersFrom } from "./adapt";
import type { RiskOverview, SupplierCase, SupplierScore } from "./types";
import type {
  AdminUsers,
  ArrivalsResponse,
  AssignedUser,
  AssistantAnswer,
  ConfirmationAction,
  ConfirmationActionResponse,
  ConfirmationReply,
  Connections,
  ErpConnection,
  ErpSettings,
  ExportRun,
  GmailConnection,
  GmailSettings,
  ConfirmationsResponse,
  CustomerImpact,
  DayDecisions,
  DayStatus,
  DecisionResponse,
  DecisionsResponse,
  DraftUse,
  DraftUseResponse,
  EmailText,
  EventDetail,
  EventsResponse,
  Lang,
  LinksResponse,
  MeResponse,
  Mode,
  MrpResponse,
  PlannerAction,
  ReplyUse,
  ReplyUseResponse,
  SimInfo,
  SupplierDraft,
  SuppliersResponse,
  WhatIf,
} from "./engine";

export const ERROR_CODES = [
  "bad_as_of",
  "bad_key",
  "bad_param",
  "bad_body",
  "bad_reason",
  "unauthorized",
  "forbidden",
  "not_found",
  "changed",
  "after_data",
  "refused",
  "agent_error",
  "data_unavailable",
  "timeout",
  "network",
] as const;
export type ErrorCode = (typeof ERROR_CODES)[number];

export class ApiError extends Error {
  constructor(
    readonly code: ErrorCode,
    readonly status: number,
  ) {
    super(code);
    this.name = "ApiError";
  }
}

/** A little above the server's 10 s limit towards the agent, so its `timeout` code arrives first. */
export const TIMEOUT_MS = 15_000;

const BY_STATUS: Record<number, ErrorCode> = {
  401: "unauthorized",
  403: "forbidden",
  404: "not_found",
  409: "changed",
  422: "after_data",
  503: "data_unavailable",
  504: "timeout",
};

function isCode(value: unknown): value is ErrorCode {
  return typeof value === "string" && (ERROR_CODES as readonly string[]).includes(value);
}

/** The code of a failed response: the body's `error` when it is a known code, else by status. */
export async function errorOf(response: Response): Promise<ApiError> {
  let code: unknown;
  try {
    code = ((await response.json()) as { error?: unknown } | null)?.error;
  } catch {
    code = undefined; // not JSON (a proxy's error page): the status decides
  }
  return new ApiError(isCode(code) ? code : (BY_STATUS[response.status] ?? "agent_error"), response.status);
}

type Params = Record<string, string | undefined>;

/**
 * The calls still waiting for an answer. Sign-out waits for them: every answer that passes the
 * web's proxy renews the session cookie, and one landing after the sign-out's deletion would sign
 * the user back in. Each call ends within TIMEOUT_MS, so the wait is bounded.
 */
const inFlight = new Set<Promise<unknown>>();
/** Set while signing out: a call started then (a section mounting late) would renew the cookie too. */
let signingOut = false;

function call<T>(method: "GET" | "POST", path: string, params: Params, body?: unknown): Promise<T> {
  if (signingOut && path !== "/sign-out") return Promise.reject(new ApiError("unauthorized", 401));
  const pending = send<T>(method, path, params, body);
  inFlight.add(pending);
  const done = () => inFlight.delete(pending);
  pending.then(done, done);
  return pending;
}

async function send<T>(method: "GET" | "POST", path: string, params: Params, body?: unknown): Promise<T> {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) if (value !== undefined) query.set(name, value);
  const qs = query.toString();
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(`/api/ui${path}${qs ? `?${qs}` : ""}`, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "manual",
      headers: body === undefined ? { Accept: "application/json" } : { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
  } catch {
    throw new ApiError(controller.signal.aborted ? "timeout" : "network", 0);
  } finally {
    window.clearTimeout(timer);
  }
  // a redirect can only be the login page: the session ended
  if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400)) throw new ApiError("unauthorized", 401);
  if (!response.ok) throw await errorOf(response);
  return (await response.json()) as T;
}

const enc = encodeURIComponent;

// ------------------------------------------------------------------ the day's run (#51)
/** How often a day still computing is asked about again, and how long at most. */
export const DAY_POLL_MS = 1_000;
export const DAY_WAIT_MS = 180_000;

type DayKey = { asOf: string; mode: Mode };
let computing: DayKey | null = null;
const listeners = new Set<() => void>();

function setComputing(day: DayKey | null): void {
  computing = day;
  for (const listener of listeners) listener();
}

/** The day the agent is computing for this page, if any (`useSyncExternalStore`). */
export const computingDay = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  get: (): DayKey | null => computing,
};

const waits = new Map<string, Promise<void>>();

/**
 * Resolves when the agent holds the day's run, so the day's data call answers at once instead of
 * running into the server's 10 s limit: `/day-status` starts the run in the agent's background
 * and is asked again every DAY_POLL_MS while it says `computing` (the page shows "Computing this
 * day…" meanwhile). Concurrent calls of one day share one wait. A `failed` state or a failing
 * status call lets the data call go: it answers with the real error.
 */
export function dayReady(asOf: string, mode: Mode): Promise<void> {
  const id = `${asOf}|${mode}`;
  let wait = waits.get(id);
  if (!wait) {
    wait = untilReady({ asOf, mode }).finally(() => waits.delete(id));
    waits.set(id, wait);
  }
  return wait;
}

async function untilReady(day: DayKey): Promise<void> {
  const started = Date.now();
  try {
    for (;;) {
      let state: DayStatus["state"];
      try {
        ({ state } = await call<DayStatus>("GET", "/day-status", { as_of: day.asOf, mode: day.mode }));
      } catch {
        return; // the data call reports what is wrong
      }
      if (state !== "computing") return;
      if (Date.now() - started >= DAY_WAIT_MS) throw new ApiError("timeout", 0);
      setComputing(day);
      await new Promise((resolve) => window.setTimeout(resolve, DAY_POLL_MS));
    }
  } finally {
    if (computing?.asOf === day.asOf && computing.mode === day.mode) setComputing(null);
  }
}

/** A call that reads the day's engine run: after `dayReady`. */
function onDay<T>(asOf: string, mode: Mode, load: () => Promise<T>): Promise<T> {
  return dayReady(asOf, mode).then(load);
}

export const api = {
  me: () => call<MeResponse>("GET", "/me", {}),
  events: (asOf: string, mode: Mode) => onDay(asOf, mode, () => call<EventsResponse>("GET", "/events", { as_of: asOf, mode })),
  event: (asOf: string, key: string, mode: Mode) =>
    onDay(asOf, mode, () => call<EventDetail>("GET", `/events/${enc(key)}`, { as_of: asOf, mode })),
  links: (asOf: string, key: string, mode: Mode) =>
    onDay(asOf, mode, () => call<LinksResponse>("GET", `/events/${enc(key)}/links`, { as_of: asOf, mode })),
  decisions: (asOf: string, key: string) => call<DecisionsResponse>("GET", `/events/${enc(key)}/decisions`, { as_of: asOf }),
  /** Only on the planner's click, and only while the server's switch is on. */
  emailText: (asOf: string, key: string, mode: Mode) => call<EmailText>("GET", `/events/${enc(key)}/email-text`, { as_of: asOf, mode }),
  mrp: (asOf: string, key: string, mode: Mode) =>
    onDay(asOf, mode, () => call<MrpResponse>("GET", `/events/${enc(key)}/mrp`, { as_of: asOf, mode })),
  /** No actor in the body: the server takes it from the session. */
  decide: (asOf: string, key: string, mode: Mode, body: { planner_action: PlannerAction; event_key: string; reason: string }) =>
    call<DecisionResponse>("POST", `/events/${enc(key)}/decisions`, { as_of: asOf, mode }, body),
  /** Runs the email agent and writes an audit row on every call: only on the planner's click. */
  draft: (asOf: string, key: string, mode: Mode, lang: Lang) =>
    call<SupplierDraft>("GET", `/events/${enc(key)}/draft`, { as_of: asOf, mode, lang }),
  /** The kind and the language only; the draft text never leaves the browser. */
  draftUse: (asOf: string, key: string, mode: Mode, body: { kind: DraftUse; language: Lang; event_key: string }) =>
    call<DraftUseResponse>("POST", `/events/${enc(key)}/draft-use`, { as_of: asOf, mode }, body),
  /** Read-only: the engine's tools answer (the agent logs names and counts, never the text). */
  ask: (asOf: string, key: string, mode: Mode, body: { question: string; what_if?: WhatIf; lang: Lang }) =>
    call<AssistantAnswer>("POST", `/events/${enc(key)}/assistant`, { as_of: asOf, mode }, body),
  customers: (asOf: string, mode: Mode) => onDay(asOf, mode, () => call<CustomerImpact>("GET", "/customers", { as_of: asOf, mode })),
  /** The latest planner action per decided item of the day (the tabs of Supplier follow-up). */
  dayDecisions: (asOf: string, mode: Mode) => onDay(asOf, mode, () => call<DayDecisions>("GET", "/day-decisions", { as_of: asOf, mode })),
  suppliers: (asOf: string) => call<SuppliersResponse>("GET", "/suppliers", { as_of: asOf }),
  /** Order confirmations checked against the PO by the nightly, as known on the day. */
  confirmations: (asOf: string) => call<ConfirmationsResponse>("GET", "/confirmations", { as_of: asOf }),
  /** Runs the email agent and writes an audit row on every call: only on the planner's click. No lang = the supplier's language. */
  confirmationReply: (asOf: string, id: string, lang?: Lang) =>
    call<ConfirmationReply>("GET", `/confirmations/${enc(id)}/reply`, { as_of: asOf, lang }),
  /** The kind and the language only; the reply text never leaves the browser. */
  confirmationReplyUse: (asOf: string, id: string, body: { kind: ReplyUse; language: Lang }) =>
    call<ReplyUseResponse>("POST", `/confirmations/${enc(id)}/reply-use`, { as_of: asOf }, body),
  /** Record / undo / ignore a confirmation: our table and the audit log only; nothing is sent. */
  confirmationAction: (asOf: string, id: string, action: ConfirmationAction, body: { reason?: string }) =>
    call<ConfirmationActionResponse>("POST", `/confirmations/${enc(id)}/${action}`, { as_of: asOf }, body),
  /** The mail listener's new delay and confirmation emails, for the "New" marks. */
  arrivals: (asOf: string) => call<ArrivalsResponse>("GET", "/arrivals", { as_of: asOf }),
  sim: () => call<SimInfo>("GET", "/sim", {}),
  /** Admin and mrp_controller: one audit row by the signed-in user. */
  moveClock: (day: string) => call<{ day?: string }>("POST", "/sim/clock", {}, { day }),
  users: () => call<AdminUsers>("GET", "/admin/users", {}),
  assign: (id: number, body: { suppliers: string[]; buyer_codes: string[] }) =>
    call<AssignedUser>("POST", `/admin/users/${id}`, {}, body),
  /** Admin: one audit row with the old and the new role; never the caller's own role. */
  setRole: (id: number, role: string) => call<AssignedUser>("POST", `/admin/users/${id}/role`, {}, { role }),
  /** Settings > Connections (admin). Secrets are sent once and never come back. */
  connections: () => call<Connections>("GET", "/admin/connections", {}),
  saveErp: (body: ErpSettings) => call<ErpConnection>("POST", "/admin/connections/erp", {}, body),
  testErp: () => call<{ ok: boolean; error_class: string | null; tested_at: string | null }>("POST", "/admin/connections/erp/test", {}, {}),
  exportErp: () => call<ExportRun>("POST", "/admin/connections/erp/export", {}, {}),
  saveGmail: (body: GmailSettings) => call<GmailConnection>("POST", "/admin/connections/gmail", {}, body),
  /** Google's consent URL only: the state stays in an http-only cookie on the server. */
  startGmail: () => call<{ auth_url: string }>("POST", "/admin/connections/gmail/start", {}, {}),
  disconnectGmail: () => call<GmailConnection>("POST", "/admin/connections/gmail/disconnect", {}, {}),
  /** After the calls still running (see `inFlight`), so no late answer renews the session. */
  signOut: async () => {
    signingOut = true;
    await Promise.allSettled([...inFlight]);
    try {
      return await call<{ ok: boolean }>("POST", "/sign-out", {}, {});
    } finally {
      // after the answer the cookie is gone (a later call carries no session) or the sign-out failed
      // (still signed in: the app keeps working)
      signingOut = false;
    }
  },
};
export type Api = typeof api;

// ------------------------------------------------------------------ Iadi's client, on the engine
/** The day and mode every call of a page carries (from the route, else the server's day). */
export type Day = { asOf: string; mode: Mode };

/** Supplier follow-up: the day's items, each with its tab from the decision log. */
export async function listCases(day: Day): Promise<SupplierCase[]> {
  const [events, decided] = await Promise.all([api.events(day.asOf, day.mode), api.dayDecisions(day.asOf, day.mode)]);
  return casesFrom(events, decided);
}

/** Orders at risk: the same engine run as Supplier follow-up. */
export async function getRisk(day: Day): Promise<RiskOverview> {
  return riskFrom(await api.events(day.asOf, day.mode));
}

export async function listSuppliers(day: Day): Promise<SupplierScore[]> {
  return suppliersFrom(await api.suppliers(day.asOf));
}
