import type { Metadata } from "next";

import { Panel } from "@/components/data/panel";
import { ToneDot } from "@/components/data/state";
import { ThresholdsForm } from "@/components/settings/thresholds-form";
import { api } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/format";
import { getT } from "@/lib/i18n/server";
import { hasMessage, type T } from "@/lib/i18n/translate";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return { title: t("settings.title") };
}

function roleLabel(role: string, t: T): string {
  const key = `role.${role}`;
  return hasMessage(key) ? t(key) : role;
}

function StatusRow({ label, ok, detail, t }: { label: string; ok: boolean; detail: string; t: T }) {
  return (
    <li className="flex items-center gap-3 px-4 py-2.5 text-sm">
      <ToneDot tone={ok ? "ok" : "risk"} label={ok ? t("settings.ok") : t("settings.attention")} />
      <span className="w-40">{label}</span>
      <span className="text-muted-foreground">{detail}</span>
    </li>
  );
}

export default async function SettingsPage() {
  await requireAccess("/settings");
  const t = await getT();
  const { asOf } = await getAsOf();
  const [settings, health, meta] = await Promise.all([api.settings(asOf), api.health(), api.meta()]);
  return (
    <div className="mx-auto grid max-w-6xl gap-6 lg:grid-cols-[3fr_2fr]">
      <div className="flex flex-col gap-6">
        <Panel title={t("settings.thresholds")}>
          <div className="p-4">
            <ThresholdsForm thresholds={settings.thresholds} preview={settings.preview_last_week} />
          </div>
        </Panel>
        <Panel
          title={t("settings.users")}
          action={{ label: t("assign.link"), href: "/settings/assignments" }}
        >
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="px-4 py-2 font-medium">{t("settings.col.name")}</th>
                <th className="px-4 py-2 font-medium">{t("settings.col.email")}</th>
                <th className="px-4 py-2 font-medium">{t("settings.col.role")}</th>
                <th className="px-4 py-2 font-medium">{t("settings.col.status")}</th>
              </tr>
            </thead>
            <tbody>
              {settings.users.map((u) => (
                <tr key={u.id} className="border-t">
                  <td className="px-4 py-2">{u.display_name}</td>
                  <td className="px-4 py-2 text-muted-foreground">{u.email}</td>
                  <td className="px-4 py-2 capitalize">{roleLabel(u.role, t)}</td>
                  <td className="px-4 py-2">{u.is_active ? t("settings.active") : <span className="text-muted-foreground">{t("settings.deactivated")}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      </div>
      <div className="flex flex-col gap-6">
        <Panel title={t("settings.status")}>
          <ul className="divide-y">
            <StatusRow t={t} label={t("settings.database")} ok={health.db.ok} detail={health.db.ok ? t("settings.connected") : health.db.detail} />
            <StatusRow
              t={t}
              label={t("settings.llm")}
              ok={health.llm.reachable && health.llm.model_available}
              detail={health.llm.reachable ? (health.llm.model_available ? health.llm.model : health.llm.detail) : t("settings.ollamaDown")}
            />
            <StatusRow
              t={t}
              label={t("settings.data")}
              ok
              detail={`${meta.synthetic ? t("settings.synthetic") : t("settings.real")} · ${formatDate(meta.data_start)} – ${formatDate(meta.data_end)}`}
            />
            <StatusRow
              t={t}
              label={t("settings.lastImport")}
              ok={health.last_import !== null}
              detail={health.last_import?.finished_at ? formatDateTime(health.last_import.finished_at, t.locale) : t("settings.importLater")}
            />
          </ul>
        </Panel>
        <Panel title={t("settings.doNotChase")}>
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
            <p className="px-4 py-3 text-sm text-muted-foreground">{t("settings.nobody")}</p>
          )}
        </Panel>
        <Panel title={t("settings.holidays", { year: asOf.slice(0, 4) })}>
          <ul className="grid grid-cols-2 gap-x-4 gap-y-1 px-4 py-3 text-sm">
            {settings.holidays.map((d) => (
              <li key={d} className="tabular-nums">
                {formatDate(d)}
              </li>
            ))}
          </ul>
          <p className="border-t px-4 py-2 text-xs text-muted-foreground">{t("settings.closures")}</p>
        </Panel>
      </div>
    </div>
  );
}
