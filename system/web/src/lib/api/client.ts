import "server-only";

import type { Locale } from "@/lib/i18n/config";
import { z } from "zod";

import { agentConfig } from "@/lib/api/config";
import { userHeader } from "@/lib/api/user-header";

import { AssignedUser, Assignments, Connections, ConsentStart, ErpConnection, ExportRun, GmailConnection, ProbeResult } from "@/lib/api/schemas";
import {
  ArrivalsResponse,
  AssistantAnswer,
  type ConfirmationAction,
  ConfirmationActionResponse,
  ConfirmationReply,
  ConfirmationsResponse,
  ReplyUseResponse,
  CustomerImpactResponse,
  DayDecisionsResponse,
  DayStatus,
  DecisionResponse,
  DraftUseResponse,
  SupplierDraft,
  DecisionsResponse,
  EmailText,
  EventDetail,
  EventsMeta,
  EventsResponse,
  LinksResponse,
  MrpResponse,
  SuppliersResponse,
  type ArrivalMode,
  type PlannerAction,
  type WhatIfInput,
} from "@/lib/api/events";
import { SimClock, SimInfo } from "@/lib/api/sim";

export const TIMEOUT_MS = 10_000;
/**
 * `/ui/events-meta` alone may wait for the package's engine to be built once per data version
 * (~11-13 s on the live package: at API start, while the agent's warm-up holds it, or after a
 * new package). Every `/api/ui/*` call reads it first, so it alone gets a longer limit; the
 * day's runs keep TIMEOUT_MS.
 */
export const META_TIMEOUT_MS = 30_000;

export class AgentError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "AgentError";
  }
}

export class NotFoundError extends AgentError {}

export { agentConfig } from "@/lib/api/config";

type Params = Record<string, string | number | readonly string[] | undefined | null>;

export function buildQuery(params: Params): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => qs.append(key, String(v)));
    else qs.set(key, String(value));
  }
  const s = qs.toString();
  return s ? `?${s}` : "";
}

async function get<T extends z.ZodType>(path: string, schema: T, params: Params = {}, timeoutMs = TIMEOUT_MS): Promise<z.infer<T>> {
  const { baseUrl, token } = agentConfig();
  const response = await fetch(`${baseUrl}${path}${buildQuery(params)}`, {
    headers: { "X-Internal-Token": token, ...(await userHeader()) },
    cache: "no-store",
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (response.status === 404) throw new NotFoundError(`${path} not found`, 404);
  if (!response.ok) throw new AgentError(`agent ${path} failed with status ${response.status}`, response.status);
  return schema.parse(await response.json());
}

async function send<T extends z.ZodType>(method: "POST" | "PUT", path: string, schema: T, body: unknown, params: Params = {}): Promise<z.infer<T>> {
  const { baseUrl, token } = agentConfig();
  const response = await fetch(`${baseUrl}${path}${buildQuery(params)}`, {
    method,
    headers: { "X-Internal-Token": token, "Content-Type": "application/json", ...(await userHeader()) },
    body: JSON.stringify(body),
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (response.status === 404) throw new NotFoundError(`${path} not found`, 404);
  if (!response.ok) throw new AgentError(`agent ${path} failed with status ${response.status}`, response.status);
  return schema.parse(await response.json());
}

function post<T extends z.ZodType>(path: string, schema: T, body: unknown, params: Params = {}): Promise<z.infer<T>> {
  return send("POST", path, schema, body, params);
}

const enc = encodeURIComponent;

export const api = {
  // impact events (#11): the day's announced and predicted items
  eventsMeta: () => get("/ui/events-meta", EventsMeta, {}, META_TIMEOUT_MS),
  // never waits for the run: starts it in the background and says `computing` (#51)
  dayStatus: (asOf: string, mode: ArrivalMode) => get("/ui/day-status", DayStatus, { as_of: asOf, mode }),
  events: (asOf: string, mode: ArrivalMode, source: string) =>
    get("/ui/events", EventsResponse, { as_of: asOf, mode, source, limit: 1000 }),
  event: (asOf: string, key: string, mode: ArrivalMode) => get(`/ui/events/${enc(key)}`, EventDetail, { as_of: asOf, mode }),
  eventLinks: (asOf: string, key: string, mode: ArrivalMode) =>
    get(`/ui/events/${enc(key)}/links`, LinksResponse, { as_of: asOf, mode }),
  eventDecisions: (asOf: string, key: string) => get(`/ui/events/${enc(key)}/decisions`, DecisionsResponse, { as_of: asOf }),
  // the email's text: 404 unless SHOW_EMAIL_TEXT is on and the package holds email_bodies
  eventEmailText: (asOf: string, key: string, mode: ArrivalMode) => get(`/ui/events/${enc(key)}/email-text`, EmailText, { as_of: asOf, mode }),
  // Cyberplan's proposal per production order of the event (mrp_moves known at as_of)
  eventMrp: (asOf: string, key: string, mode: ArrivalMode) => get(`/ui/events/${enc(key)}/mrp`, MrpResponse, { as_of: asOf, mode }),
  // `event_key` = the item the page showed: 409 when the route key names another event since a new night
  eventDecide: (asOf: string, key: string, mode: ArrivalMode, body: { planner_action: PlannerAction; event_key: string; reason: string; actor: string }) =>
    post(`/ui/events/${enc(key)}/decision`, DecisionResponse, body, { as_of: asOf, mode }),
  // supplier draft per language (#12 step 4): drafts only, nothing is ever sent
  eventDraft: (asOf: string, key: string, mode: ArrivalMode, lang: Locale) =>
    get(`/ui/events/${enc(key)}/draft`, SupplierDraft, { as_of: asOf, mode, lang }),
  eventDraftUse: (asOf: string, key: string, mode: ArrivalMode, body: { kind: "draft_copied" | "draft_opened"; language: Locale; event_key: string; actor: string }) =>
    post(`/ui/events/${enc(key)}/draft-use`, DraftUseResponse, body, { as_of: asOf, mode }),
  // supplier assignments (#12, admin only: the agent checks manage_users)
  assignments: () => get("/ui/admin/assignments", Assignments),
  setAssignments: (userId: number, body: { suppliers: string[]; buyer_codes: string[] }) =>
    send("PUT", `/ui/admin/assignments/${userId}`, AssignedUser, body),
  // one audit row with the old and the new role; 409 on the caller's own role
  setRole: (userId: number, role: string) => send("PUT", `/ui/admin/users/${userId}/role`, AssignedUser, { role }),
  // connections (admin): ERP database and Gmail; secrets are write-only, never in an answer
  connections: () => get("/ui/admin/connections", Connections),
  saveErp: (body: Record<string, unknown>) => send("PUT", "/ui/admin/connections/erp", ErpConnection, body),
  testErp: () => post("/ui/admin/connections/erp/test", ProbeResult, {}),
  exportErp: () => post("/ui/admin/connections/erp/export", ExportRun, {}),
  saveGmail: (body: Record<string, unknown>) => send("PUT", "/ui/admin/connections/gmail", GmailConnection, body),
  startGmail: () => post("/ui/admin/connections/gmail/start", ConsentStart, {}),
  gmailCallback: (body: { state: string; code: string }) => post("/ui/admin/connections/gmail/callback", GmailConnection, body),
  disconnectGmail: () => post("/ui/admin/connections/gmail/disconnect", GmailConnection, {}),
  // simulation mode (#51, #54): `{ enabled: false }` unless the agent has SIM_ROOT and SIM_ID
  sim: () => get("/ui/sim", SimInfo),
  simClock: () => get("/ui/sim/clock", SimClock),
  // admin and mrp_controller only (403 otherwise); one appended audit row, nothing else written
  setSimClock: (day: string, actor: string) => post("/ui/sim/clock", SimClock, { day, actor }),
  // customer deliveries at risk (B6): the day's engine links by customer line (view_customers)
  customerImpact: (asOf: string, mode: ArrivalMode) => get("/ui/customer-impact", CustomerImpactResponse, { as_of: asOf, mode, limit: 5000 }),
  // the latest planner action per decided item of the day (Supplier follow-up's tabs)
  dayDecisions: (asOf: string, mode: ArrivalMode) => get("/ui/day-decisions", DayDecisionsResponse, { as_of: asOf, mode }),
  // supplier analysis: per account, only what was known at as_of
  suppliers: (asOf: string) => get("/ui/suppliers", SuppliersResponse, { as_of: asOf, limit: 1000 }),
  // order confirmations checked against the PO by the nightly, as known at as_of (#53)
  confirmations: (asOf: string) => get("/ui/confirmations", ConfirmationsResponse, { as_of: asOf, limit: 2000 }),
  // the mail listener's new delay and confirmation emails (the UI's "New" marks)
  arrivals: (asOf: string) => get("/ui/arrivals", ArrivalsResponse, { as_of: asOf }),
  // the suggested reply of one confirmation: the plan and the Email agent's draft (an audit row per call)
  confirmationReply: (asOf: string, id: string, lang: Locale | undefined) =>
    get(`/ui/confirmations/${enc(id)}/reply`, ConfirmationReply, { as_of: asOf, lang }),
  confirmationReplyUse: (asOf: string, id: string, body: { kind: "reply_copied" | "reply_opened" | "reply_sent"; language: Locale; actor: string }) =>
    post(`/ui/confirmations/${enc(id)}/reply-use`, ReplyUseResponse, body, { as_of: asOf }),
  // the planner's record / undo / ignore on a confirmation: our table and the audit log only (30 Nov 2026)
  confirmationAction: (asOf: string, id: string, action: ConfirmationAction, body: { actor: string; reason?: string }) =>
    post(`/ui/confirmations/${enc(id)}/${action}`, ConfirmationActionResponse, body, { as_of: asOf }),
  eventAssistant: (asOf: string, key: string, mode: ArrivalMode, body: { question: string; what_if?: WhatIfInput; lang?: Locale; actor?: string }) =>
    post(`/ui/events/${enc(key)}/assistant`, AssistantAnswer, body, { as_of: asOf, mode }),
};
