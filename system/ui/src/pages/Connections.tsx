import { useState } from "react";

import { ApiError, api, type ErrorCode } from "../api/client";
import type { Connections as ConnectionsData, ErpConnection, ErpSettings, GmailConnection, Lang } from "../api/engine";
import { useLoad } from "../api/useLoad";
import { fill, fmtDayTime, fmtNum } from "../format";
import { ui, type UiKey } from "../labels";
import { Loading, errorText } from "../ui/States";

/** Google's redirect back lands on the web's route handler at this path (system/web). */
export const CALLBACK_PATH = "/api/connections/gmail/callback";
export const GMAIL_RESULTS = ["connected", "denied", "state", "error", "forbidden"] as const;
export type GmailResult = (typeof GMAIL_RESULTS)[number];

/** The outcome the callback put in the hash route (`#/settings?gmail=connected`), if any. */
export function gmailResult(hash: string): GmailResult | null {
  const value = new URLSearchParams(hash.split("?")[1] ?? "").get("gmail");
  return (GMAIL_RESULTS as readonly string[]).includes(value ?? "") ? (value as GmailResult) : null;
}

/** A label by key prefix (`connStatus_`, `run_`), the raw value when there is none. */
export function labelOf(lang: Lang, prefix: string, value: string | null | undefined): string {
  if (!value) return "—";
  const key = `${prefix}${value}` as UiKey;
  return key in ui[lang] ? ui[lang][key] : value;
}

export function when(iso: string | null | undefined, lang: Lang): string {
  if (!iso) return ui[lang].never;
  const { day, time } = fmtDayTime(iso, lang);
  return `${day} ${time}`;
}

/** "07:00:00" (the agent) -> "07:00" (an <input type=time>); empty -> null. */
export function hhmm(value: string | null | undefined): string {
  return value ? value.slice(0, 5) : "";
}

const codeOf = (failure: unknown): ErrorCode => (failure instanceof ApiError ? failure.code : "agent_error");

/** A write-only secret: once saved it shows "•••• saved" and a Replace button, never the value. */
function SecretField({ label, saved, value, onChange, lang }: { label: string; saved: boolean; value: string; onChange: (next: string) => void; lang: Lang }) {
  const t = ui[lang];
  const [replacing, setReplacing] = useState(!saved);
  if (!replacing) {
    return (
      <div className="connection-secret">
        <span>{label}</span>
        <span data-testid="secret-saved">{t.secretSaved}</span>
        <button type="button" className="link-button" onClick={() => setReplacing(true)}>
          {t.secretReplace}
        </button>
      </div>
    );
  }
  return (
    <label>
      <span>{label}</span>
      <input type="password" autoComplete="new-password" value={value} onChange={(event) => onChange(event.target.value)} />
      {saved && (
        <button
          type="button"
          className="link-button"
          onClick={() => {
            onChange("");
            setReplacing(false);
          }}
        >
          {t.secretKeep}
        </button>
      )}
    </label>
  );
}

function erpForm(erp: ErpConnection): ErpSettings {
  return {
    engine: erp.engine,
    host: erp.host,
    port: erp.port,
    database: erp.database,
    username: erp.username,
    tls: erp.tls,
    readonly_login: erp.readonly_login,
    output_dir: erp.output_dir,
    schedule: {
      enabled: erp.schedule.enabled,
      hourly_from: hhmm(erp.schedule.hourly_from) || null,
      hourly_to: hhmm(erp.schedule.hourly_to) || null,
      daily_at: hhmm(erp.schedule.daily_at) || null,
    },
  };
}

type CardProps<T> = { data: T; configured: boolean; lang: Lang; notify: (message: string) => void; onChanged: () => void };

/** The ERP database: settings, Test connection, the schedule, Run export now and the last run. */
function ErpCard({ data: erp, configured, lang, notify, onChanged }: CardProps<ErpConnection>) {
  const t = ui[lang];
  const [form, setForm] = useState<ErpSettings>(() => erpForm(erp));
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState<"save" | "test" | "export" | null>(null);
  const [message, setMessage] = useState<{ text: string; alert: boolean } | null>(null);
  const set = (patch: Partial<ErpSettings>) => setForm((current) => ({ ...current, ...patch }));
  const setSchedule = (patch: Partial<ErpSettings["schedule"]>) => setForm((current) => ({ ...current, schedule: { ...current.schedule, ...patch } }));
  const fail = (failure: unknown) => setMessage({ text: errorText(codeOf(failure), lang, ""), alert: true });

  const save = () => {
    setPending("save");
    setMessage(null);
    api.saveErp(password ? { ...form, password } : form).then(
      () => {
        setPending(null);
        notify(t.connectionSaved);
        onChanged();
      },
      (failure: unknown) => {
        setPending(null);
        fail(failure);
      },
    );
  };

  const test = () => {
    setPending("test");
    setMessage(null);
    api.testErp().then(
      (result) => {
        setPending(null);
        setMessage(result.ok ? { text: t.testOk, alert: false } : { text: fill(t.testFailed, { code: result.error_class ?? "?" }), alert: true });
      },
      (failure: unknown) => {
        setPending(null);
        fail(failure);
      },
    );
  };

  const runExport = () => {
    setPending("export");
    setMessage(null);
    api.exportErp().then(
      () => {
        setPending(null);
        notify(t.exportQueued);
        onChanged();
      },
      (failure: unknown) => {
        setPending(null);
        if (codeOf(failure) === "changed") setMessage({ text: t.exportBusy, alert: true });
        else fail(failure);
      },
    );
  };

  const last = erp.last_export;
  const rows = last ? Object.values(last.counts).reduce((sum, n) => sum + n, 0) : 0;
  const busy = pending !== null || !configured;

  return (
    <section className="table-card connection-card" aria-labelledby="erp-title" data-testid="erp-card">
      <div className="table-title">
        <div>
          <h2 id="erp-title">{t.erpTitle}</h2>
          <p>{t.erpHint}</p>
        </div>
        <span className="connection-status" data-testid="erp-status">
          {labelOf(lang, "connStatus_", erp.status)}
        </span>
      </div>
      <div className="connection-fields">
        <label>
          <span>{t.erpEngine}</span>
          <select value={form.engine} onChange={(event) => set({ engine: event.target.value as ErpSettings["engine"] })}>
            <option value="mssql">SQL Server</option>
            <option value="postgresql">PostgreSQL</option>
          </select>
        </label>
        <label>
          <span>{t.erpHost}</span>
          <input value={form.host} onChange={(event) => set({ host: event.target.value })} autoComplete="off" />
        </label>
        <label>
          <span>{t.erpPort}</span>
          <input type="number" min={1} max={65535} value={form.port ?? ""} onChange={(event) => set({ port: event.target.value ? Number(event.target.value) : null })} />
        </label>
        <label>
          <span>{t.erpDatabase}</span>
          <input value={form.database} onChange={(event) => set({ database: event.target.value })} autoComplete="off" />
        </label>
        <label>
          <span>{t.erpUser}</span>
          <input value={form.username} onChange={(event) => set({ username: event.target.value })} autoComplete="off" />
        </label>
        <SecretField label={t.erpPassword} saved={erp.password_saved} value={password} onChange={setPassword} lang={lang} />
        <label className="connection-check">
          <input type="checkbox" checked={form.tls} onChange={(event) => set({ tls: event.target.checked })} />
          <span>{t.erpTls}</span>
        </label>
        <label className="connection-check">
          <input type="checkbox" checked={form.readonly_login} onChange={(event) => set({ readonly_login: event.target.checked })} />
          <span>{t.erpReadonly}</span>
        </label>
        <label>
          <span>{t.erpOutput}</span>
          <input value={form.output_dir} onChange={(event) => set({ output_dir: event.target.value })} autoComplete="off" />
        </label>
        <label className="connection-check">
          <input type="checkbox" checked={form.schedule.enabled} onChange={(event) => setSchedule({ enabled: event.target.checked })} />
          <span>{t.scheduleOn}</span>
        </label>
        <div className="connection-schedule">
          <label>
            <span>{t.scheduleFrom}</span>
            <input type="time" value={form.schedule.hourly_from ?? ""} onChange={(event) => setSchedule({ hourly_from: event.target.value || null })} />
          </label>
          <label>
            <span>{t.scheduleTo}</span>
            <input type="time" value={form.schedule.hourly_to ?? ""} onChange={(event) => setSchedule({ hourly_to: event.target.value || null })} />
          </label>
          <label>
            <span>{t.scheduleDaily}</span>
            <input type="time" value={form.schedule.daily_at ?? ""} onChange={(event) => setSchedule({ daily_at: event.target.value || null })} />
          </label>
        </div>
      </div>
      <div className="connection-actions">
        <button type="button" className="state-action" disabled={busy} onClick={save}>
          {pending === "save" ? t.saving : t.saveConnection}
        </button>
        <button type="button" className="state-action" disabled={busy || erp.status === "not_configured"} onClick={test}>
          {pending === "test" ? t.testing : t.testConnection}
        </button>
        <button type="button" className="state-action" disabled={busy || !erp.export_enabled || erp.status === "not_configured"} onClick={runExport}>
          {t.runExport}
        </button>
      </div>
      {message && (
        <p className="inline-alert" role={message.alert ? "alert" : "status"}>
          {message.text}
        </p>
      )}
      <ul className="connection-facts">
        <li>{fill(t.lastTest, { when: when(erp.last_tested_at, lang) })}</li>
        {erp.last_error_class && <li>{fill(t.lastError, { code: erp.last_error_class })}</li>}
        {!erp.export_enabled && <li>{t.exportOff}</li>}
        {erp.unmapped.length > 0 && <li data-testid="erp-unmapped">{fill(t.unmappedTables, { tables: erp.unmapped.join(", ") })}</li>}
        <li data-testid="erp-last-export">
          {last
            ? `${fill(t.lastExport, { status: labelOf(lang, "run_", last.outcome ?? last.status), when: when(last.finished_at ?? last.created_at, lang) })} · ${fill(t.lastExportRows, { rows: fmtNum(rows, lang), tables: Object.keys(last.counts).length })}${last.error_class ? ` · ${last.error_class}` : ""}`
            : fill(t.lastExport, { status: "—", when: t.never })}
        </li>
      </ul>
    </section>
  );
}

/** Gmail: the OAuth client, the redirect URI to paste into Google, Connect / Disconnect, the last sync. */
function GmailCard({ data: gmail, configured, lang, notify, onChanged }: CardProps<GmailConnection>) {
  const t = ui[lang];
  const [clientId, setClientId] = useState(gmail.client_id);
  const [redirect, setRedirect] = useState(gmail.redirect_uri || `${window.location.origin}${CALLBACK_PATH}`);
  const [secret, setSecret] = useState("");
  const [pending, setPending] = useState<"save" | "connect" | "disconnect" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const busy = pending !== null || !configured;
  const ready = Boolean(gmail.client_id && gmail.redirect_uri && gmail.client_secret_saved);

  const run = <T,>(what: "save" | "connect" | "disconnect", call: () => Promise<T>, done: (value: T) => void) => {
    setPending(what);
    setError(null);
    call().then(
      (value) => {
        setPending(null);
        done(value);
      },
      (failure: unknown) => {
        setPending(null);
        const code = codeOf(failure);
        setError(code === "changed" && what === "connect" ? t.gmailSaveFirst : errorText(code, lang, ""));
      },
    );
  };

  const copy = () => {
    void navigator.clipboard?.writeText(redirect).then(() => notify(t.uriCopied));
  };

  return (
    <section className="table-card connection-card" aria-labelledby="gmail-title" data-testid="gmail-card">
      <div className="table-title">
        <div>
          <h2 id="gmail-title">{t.gmailTitle}</h2>
          <p>{t.gmailHint}</p>
        </div>
        <span className="connection-status" data-testid="gmail-status">
          {gmail.connected && gmail.account ? fill(t.gmailConnected, { account: gmail.account }) : t.gmailNotConnected}
        </span>
      </div>
      <div className="connection-fields">
        <label>
          <span>{t.gmailClientId}</span>
          <input value={clientId} onChange={(event) => setClientId(event.target.value)} autoComplete="off" />
        </label>
        <SecretField label={t.gmailClientSecret} saved={gmail.client_secret_saved} value={secret} onChange={setSecret} lang={lang} />
        <label className="connection-wide">
          <span>{t.gmailRedirect}</span>
          <span className="connection-copy">
            <input value={redirect} onChange={(event) => setRedirect(event.target.value)} autoComplete="off" />
            <button type="button" className="link-button" onClick={copy}>
              {t.copy}
            </button>
          </span>
        </label>
      </div>
      <div className="connection-actions">
        <button
          type="button"
          className="state-action"
          disabled={busy}
          onClick={() =>
            run("save", () => api.saveGmail(secret ? { client_id: clientId, redirect_uri: redirect, client_secret: secret } : { client_id: clientId, redirect_uri: redirect }), () => {
              notify(t.connectionSaved);
              onChanged();
            })
          }
        >
          {pending === "save" ? t.saving : t.saveConnection}
        </button>
        {gmail.connected ? (
          <button
            type="button"
            className="state-action"
            disabled={busy}
            onClick={() =>
              run("disconnect", api.disconnectGmail, () => {
                notify(t.gmailDisconnected);
                onChanged();
              })
            }
          >
            {t.gmailDisconnect}
          </button>
        ) : (
          <button type="button" className="state-action" disabled={busy || !ready} onClick={() => run("connect", api.startGmail, ({ auth_url }) => window.location.assign(auth_url))}>
            {t.gmailConnect}
          </button>
        )}
      </div>
      {!ready && !gmail.connected && <p className="inline-alert">{t.gmailSaveFirst}</p>}
      {error && (
        <p className="inline-alert" role="alert">
          {error}
        </p>
      )}
      <ul className="connection-facts">
        <li>{fill(t.gmailLastSync, { when: when(gmail.last_sync_at, lang) })}</li>
        {gmail.last_error_class && <li>{fill(t.lastError, { code: gmail.last_error_class })}</li>}
        <li>
          <code>{gmail.scope}</code>
        </li>
      </ul>
    </section>
  );
}

/** Settings > Connections (admin): the ERP database for the export job and the Gmail mailbox. */
export function ConnectionsSection({ lang, notify }: { lang: Lang; notify: (message: string) => void }) {
  const t = ui[lang];
  const data = useLoad<ConnectionsData>("admin-connections", api.connections);
  const [result] = useState(() => gmailResult(window.location.hash));

  return (
    <div className="connections" data-testid="connections">
      <section className="welcome connections-head">
        <div>
          <h2>{t.connectionsTitle}</h2>
          <p>{t.connectionsDescription}</p>
        </div>
      </section>
      {result && (
        <p className="inline-alert" role={result === "connected" ? "status" : "alert"} data-testid="gmail-result">
          {t[`gmail_${result}`]}
        </p>
      )}
      {data.state === "loading" && <Loading lang={lang} />}
      {data.state === "error" && (
        <p className="inline-alert" role="alert">
          {errorText(data.code, lang, "")}
        </p>
      )}
      {data.state === "ok" && (
        <>
          {!data.data.configured && (
            <p className="inline-alert" role="alert" data-testid="not-configured">
              {t.connNotConfigured}
            </p>
          )}
          <ErpCard data={data.data.erp} configured={data.data.configured} lang={lang} notify={notify} onChanged={data.reload} />
          <GmailCard data={data.data.gmail} configured={data.data.configured} lang={lang} notify={notify} onChanged={data.reload} />
        </>
      )}
    </div>
  );
}
