/** Zod mirror of the agent's admin API (`api/admin.py`): users, roles and supplier assignments. */
import { z } from "zod";

export const AssignedUser = z.object({
  id: z.number().int(),
  display_name: z.string(),
  email: z.string(),
  role: z.string(),
  scoped: z.boolean(),
  suppliers: z.array(z.string()),
  buyer_codes: z.array(z.string()),
});
export type AssignedUser = z.infer<typeof AssignedUser>;

export const Assignments = z.object({
  role_model: z.enum(["legacy", "v2"]),
  scoping: z.boolean(),
  users: z.array(AssignedUser),
  supplier_accounts: z.array(z.string()),
  buyer_codes: z.array(z.string()),
});
export type Assignments = z.infer<typeof Assignments>;

/** Zod mirror of the agent's connections API (`api/connections.py`). Secrets never come back: only `*_saved` flags. */
export const Schedule = z.object({
  enabled: z.boolean(),
  hourly_from: z.string().nullable(),
  hourly_to: z.string().nullable(),
  daily_at: z.string().nullable(),
});

export const ExportRun = z.object({
  id: z.number().int(),
  status: z.string(),
  outcome: z.string().nullable(),
  trigger: z.string().nullable(),
  created_at: z.string(),
  started_at: z.string().nullable(),
  finished_at: z.string().nullable(),
  counts: z.record(z.string(), z.number()),
  unmapped: z.array(z.string()),
  error_class: z.string().nullable(),
});

export const ErpConnection = z.object({
  engine: z.enum(["mssql", "postgresql"]),
  host: z.string(),
  port: z.number().int().nullable(),
  database: z.string(),
  username: z.string(),
  tls: z.boolean(),
  readonly_login: z.boolean(),
  output_dir: z.string(),
  schedule: Schedule,
  password_saved: z.boolean(),
  status: z.string(),
  last_tested_at: z.string().nullable(),
  last_error_class: z.string().nullable(),
  updated_at: z.string().nullable(),
  export_enabled: z.boolean(),
  unmapped: z.array(z.string()),
  last_export: ExportRun.nullable(),
});

export const GmailConnection = z.object({
  client_id: z.string(),
  redirect_uri: z.string(),
  client_secret_saved: z.boolean(),
  connected: z.boolean(),
  account: z.string().nullable(),
  status: z.string(),
  connected_at: z.string().nullable(),
  last_sync_at: z.string().nullable(),
  last_error_class: z.string().nullable(),
  scope: z.string(),
});

export const Connections = z.object({ configured: z.boolean(), erp: ErpConnection, gmail: GmailConnection });
export type Connections = z.infer<typeof Connections>;

export const ProbeResult = z.object({ ok: z.boolean(), error_class: z.string().nullable(), tested_at: z.string().nullable() });
export const ConsentStart = z.object({ auth_url: z.string().url(), state: z.string().min(20) });
