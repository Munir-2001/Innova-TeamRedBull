import "server-only";

import type { Locale } from "@/lib/i18n/config";
import { z } from "zod";

import { agentConfig } from "@/lib/api/config";
import { userHeader } from "@/lib/api/user-header";

import {
  Counts,
  CustomerDeliveriesPage,
  EmailBody,
  FollowUpsPage,
  Health,
  InboxPage,
  LineDetail,
  LinesPage,
  AssignedUser,
  Assignments,
  PlannersPage,
  Meta,
  SearchResult,
  SettingsOverview,
  SupplierDetail,
  SuppliersPage,
  Today,
} from "@/lib/api/schemas";
import {
  AssistantAnswer,
  DecisionResponse,
  DraftUseResponse,
  SupplierDraft,
  DecisionsResponse,
  DemoCasesResponse,
  DemoResetResponse,
  EmailText,
  EventDetail,
  EventsMeta,
  EventsResponse,
  LinksResponse,
  type ArrivalMode,
  type PlannerAction,
  type WhatIfInput,
} from "@/lib/api/events";

const TIMEOUT_MS = 10_000;
const QueueResult = z.object({ id: z.number(), status: z.string() });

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

async function get<T extends z.ZodType>(path: string, schema: T, params: Params = {}): Promise<z.infer<T>> {
  const { baseUrl, token } = agentConfig();
  const response = await fetch(`${baseUrl}${path}${buildQuery(params)}`, {
    headers: { "X-Internal-Token": token, ...(await userHeader()) },
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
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
  meta: () => get("/ui/meta", Meta),
  health: () => get("/health", Health),
  today: (asOf: string) => get("/today", Today, { as_of: asOf }),
  counts: (asOf: string) => get("/counts", Counts, { as_of: asOf }),
  lines: (asOf: string, filters: Params = {}) => get("/lines", LinesPage, { as_of: asOf, ...filters }),
  line: (asOf: string, key: string) => get(`/lines/${enc(key)}`, LineDetail, { as_of: asOf }),
  email: (asOf: string, id: number) => get(`/emails/${id}`, EmailBody, { as_of: asOf }),
  followups: (asOf: string, status: "to_approve" | "sent") =>
    get("/followups", FollowUpsPage, { as_of: asOf, status }),
  inbox: (asOf: string) => get("/inbox", InboxPage, { as_of: asOf }),
  suppliers: (asOf: string) => get("/suppliers", SuppliersPage, { as_of: asOf }),
  planners: () => get("/planners", PlannersPage, {}),
  queue: (asOf: string, status: "to_approve" | "sent") => get("/queue", FollowUpsPage, { as_of: asOf, status }),
  queueApprove: (id: number, actor: string) => post(`/queue/${id}/approve`, QueueResult, { actor }),
  queueBulkApprove: (ids: number[], actor: string) => post("/queue/approve", z.array(QueueResult), { ids, actor }),
  queueReject: (id: number, actor: string, reason: string) => post(`/queue/${id}/reject`, QueueResult, { actor, reason }),
  queueEdit: (id: number, actor: string, subject: string, body: string) =>
    post(`/queue/${id}/edit`, QueueResult, { actor, subject, body }),
  queueUndo: (id: number, actor: string) => post(`/queue/${id}/undo`, QueueResult, { actor }),
  customerDeliveries: (asOf: string) => get("/customer-deliveries", CustomerDeliveriesPage, { as_of: asOf }),
  supplier: (asOf: string, account: string) => get(`/suppliers/${enc(account)}`, SupplierDetail, { as_of: asOf }),
  search: (asOf: string, q: string) => get("/search", SearchResult, { as_of: asOf, q }),
  settings: (asOf: string) => get("/settings/overview", SettingsOverview, { as_of: asOf }),
  // impact events (#11): the day's announced and predicted items
  eventsMeta: () => get("/ui/events-meta", EventsMeta),
  events: (asOf: string, mode: ArrivalMode, source: string) =>
    get("/ui/events", EventsResponse, { as_of: asOf, mode, source, limit: 1000 }),
  event: (asOf: string, key: string, mode: ArrivalMode) => get(`/ui/events/${enc(key)}`, EventDetail, { as_of: asOf, mode }),
  eventLinks: (asOf: string, key: string, mode: ArrivalMode) =>
    get(`/ui/events/${enc(key)}/links`, LinksResponse, { as_of: asOf, mode }),
  eventDecisions: (asOf: string, key: string) => get(`/ui/events/${enc(key)}/decisions`, DecisionsResponse, { as_of: asOf }),
  // the email's text (#12): only with SHOW_EMAIL_TEXT on (404 otherwise); never logged or exported
  eventEmailText: (asOf: string, key: string) => get(`/ui/events/${enc(key)}/email-text`, EmailText, { as_of: asOf }),
  eventDecide: (asOf: string, key: string, mode: ArrivalMode, body: { planner_action: PlannerAction; reason: string; actor: string }) =>
    post(`/ui/events/${enc(key)}/decision`, DecisionResponse, body, { as_of: asOf, mode }),
  // demo mode (#12): synthetic package only (409 otherwise)
  demoCases: () => get("/ui/demo-cases", DemoCasesResponse),
  demoReset: (actor: string) => post("/ui/demo/reset", DemoResetResponse, { actor }),
  // supplier draft per language (#12 step 4): drafts only, nothing is ever sent
  eventDraft: (asOf: string, key: string, mode: ArrivalMode, lang: Locale) =>
    get(`/ui/events/${enc(key)}/draft`, SupplierDraft, { as_of: asOf, mode, lang }),
  eventDraftUse: (asOf: string, key: string, mode: ArrivalMode, body: { kind: "draft_copied" | "draft_opened"; language: Locale; actor: string }) =>
    post(`/ui/events/${enc(key)}/draft-use`, DraftUseResponse, body, { as_of: asOf, mode }),
  // supplier assignments (#12, admin only: the agent checks manage_users)
  assignments: () => get("/ui/admin/assignments", Assignments),
  setAssignments: (userId: number, body: { suppliers: string[]; buyer_codes: string[] }) =>
    send("PUT", `/ui/admin/assignments/${userId}`, AssignedUser, body),
  eventAssistant: (asOf: string, key: string, mode: ArrivalMode, body: { question: string; what_if?: WhatIfInput; lang?: Locale }) =>
    post(`/ui/events/${enc(key)}/assistant`, AssistantAnswer, body, { as_of: asOf, mode }),
};
