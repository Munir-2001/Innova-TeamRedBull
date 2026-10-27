import type { Metadata } from "next";

import { Panel } from "@/components/data/panel";
import { ToneDot } from "@/components/data/state";
import { ThresholdsForm } from "@/components/settings/thresholds-form";
import { api } from "@/lib/api/client";
import { formatDay } from "@/lib/dates";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export const metadata: Metadata = { title: "Settings" };

function StatusRow({ label, ok, detail }: { label: string; ok: boolean; detail: string }) {
  return (
    <li className="flex items-center gap-3 px-4 py-2.5 text-sm">
      <ToneDot tone={ok ? "ok" : "risk"} label={ok ? "OK" : "Needs attention"} />
      <span className="w-40">{label}</span>
      <span className="text-muted-foreground">{detail}</span>
    </li>
  );
}

export default async function SettingsPage() {
  await requireAccess("/settings");
  const { asOf } = await getAsOf();
  const [settings, health, meta] = await Promise.all([api.settings(asOf), api.health(), api.meta()]);
  return (
    <div className="mx-auto grid max-w-6xl gap-6 lg:grid-cols-[3fr_2fr]">
      <div className="flex flex-col gap-6">
        <Panel title="Trigger thresholds">
          <div className="p-4">
            <ThresholdsForm thresholds={settings.thresholds} preview={settings.preview_last_week} />
          </div>
        </Panel>
        <Panel title="Users">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-4 py-2 font-medium">Email</th>
                <th className="px-4 py-2 font-medium">Role</th>
                <th className="px-4 py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {settings.users.map((u) => (
                <tr key={u.id} className="border-t">
                  <td className="px-4 py-2">{u.display_name}</td>
                  <td className="px-4 py-2 text-muted-foreground">{u.email}</td>
                  <td className="px-4 py-2 capitalize">{u.role}</td>
                  <td className="px-4 py-2">{u.is_active ? "Active" : <span className="text-muted-foreground">Deactivated</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      </div>
      <div className="flex flex-col gap-6">
        <Panel title="System status">
          <ul className="divide-y">
            <StatusRow label="Database" ok={health.db.ok} detail={health.db.ok ? "Connected" : health.db.detail} />
            <StatusRow
              label="Local LLM"
              ok={health.llm.reachable && health.llm.model_available}
              detail={health.llm.reachable ? (health.llm.model_available ? health.llm.model : health.llm.detail) : "Ollama not reachable"}
            />
            <StatusRow
              label="Data"
              ok
              detail={`${meta.synthetic ? "Synthetic" : "Real"} · ${formatDay(meta.data_start)} – ${formatDay(meta.data_end, meta.data_start)}`}
            />
            <StatusRow
              label="Last import"
              ok={health.last_import !== null}
              detail={health.last_import?.finished_at ? new Date(health.last_import.finished_at).toLocaleString("en-GB") : "Import arrives in Phase 1"}
            />
          </ul>
        </Panel>
        <Panel title="Do-not-chase">
          {settings.do_not_chase.length ? (
            <ul className="divide-y">
              {settings.do_not_chase.map((s) => (
                <li key={s.account} className="flex items-center justify-between px-4 py-2.5 text-sm">
                  <span>{s.name ?? s.account}</span>
                  <span className="font-mono text-xs text-muted-foreground">{s.account}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-4 py-3 text-sm text-muted-foreground">Nobody is excluded.</p>
          )}
        </Panel>
        <Panel title={`Italian holidays ${asOf.slice(0, 4)}`}>
          <ul className="grid grid-cols-2 gap-x-4 gap-y-1 px-4 py-3 text-sm">
            {settings.holidays.map((d) => (
              <li key={d} className="tabular-nums">
                {formatDay(d)}
              </li>
            ))}
          </ul>
          <p className="border-t px-4 py-2 text-xs text-muted-foreground">Per-supplier closures are added with the trigger engine.</p>
        </Panel>
      </div>
    </div>
  );
}
