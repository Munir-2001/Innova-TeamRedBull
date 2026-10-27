import { STATES } from "@/lib/api/schemas";

type Raw = Record<string, string | string[] | undefined>;

const LINE_KEY = /^[\w.-]{1,40}$/;
const SCOPES = ["at_risk", "open", "all"] as const;
const HORIZONS = ["5", "10", "20"] as const;
const RISK_MIN = ["40", "60", "80"] as const;

function all(raw: Raw, key: string): string[] {
  const v = raw[key];
  return v === undefined ? [] : Array.isArray(v) ? v : [v];
}
function first(raw: Raw, key: string): string | undefined {
  return all(raw, key)[0];
}

export type LineFilters = {
  scope: (typeof SCOPES)[number];
  horizon_wd: number;
  state: string[];
  supplier: string[];
  group?: string;
  risk_min?: number;
  q?: string;
  planner?: number;
};

/** Whitelist-parse the Orders-at-risk URL filters; unknown values are dropped. */
export function parseLineFilters(raw: Raw): LineFilters {
  const scope = SCOPES.find((s) => s === first(raw, "scope")) ?? "at_risk";
  const horizon = HORIZONS.find((h) => h === first(raw, "horizon")) ?? "10";
  const risk = RISK_MIN.find((r) => r === first(raw, "risk"));
  const group = first(raw, "group");
  const q = first(raw, "q")?.trim().slice(0, 60);
  const planner = first(raw, "planner");
  return {
    scope,
    horizon_wd: Number(horizon),
    state: all(raw, "state").filter((s) => (STATES as readonly string[]).includes(s)),
    supplier: all(raw, "supplier").filter((s) => /^\d{4,10}$/.test(s)),
    group: group && /^\d{4}$/.test(group) ? group : undefined,
    risk_min: risk ? Number(risk) : undefined,
    q: q || undefined,
    planner: planner && /^\d{1,9}$/.test(planner) ? Number(planner) : undefined,
  };
}

export function parseLineKey(raw: Raw): string | null {
  const key = first(raw, "line");
  return key && LINE_KEY.test(key) ? key : null;
}
