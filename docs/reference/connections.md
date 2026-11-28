# Connections: the ERP database and Gmail (Settings > Connections)

Owner's decision of 28 Nov 2026 (decisions.md): the ERP database is configured from the UI and
used only by the export job; Gmail is connected through Google OAuth with read-only access to all
mail. Both are set up by an admin in **Settings > Connections**. The engine, the API and the UI keep
reading only the local package (`DATA_DIR`), exactly as before.

## 1. What the owner sets up once

### 1.1 The encryption key (`CONNECTIONS_KEY`)

The secrets (ERP password, Google client secret, Google refresh token) are stored encrypted in the
operational Postgres (`connections` table). The key is a Fernet key in the environment only: never
in the database, never in the UI, never in git.

```
cd system/agent && uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put the printed value in `.env` as `CONNECTIONS_KEY=<value>` (the API, the listener and the export
CLI all read it), then restart the API (`make dev` recreates it; Docker passes `CONNECTIONS_KEY`
through `system/infra/docker/compose.yaml`).

- Without the key, Settings shows "not set up" and every save is refused: there is no plaintext
  fallback.
- Changing the key makes the stored secrets unreadable: type the ERP password and the Google client
  secret again, and connect Gmail again.

### 1.2 The ERP export folder (`ERP_EXPORT_ROOT`)

The export job writes only under `ERP_EXPORT_ROOT` (set it in `.env` on the data machine, outside
the repo, e.g. under `REAL_DATA_ROOT` on a laptop with `MACHINE=local`). The output folder typed in
Settings must lie inside it; a path outside is refused (`output_outside_root`). Unset = the export
is off ("Run export now" disabled). The Docker containers have a read-only file system, so the
export runs on the host: `innova-agent connections export --if-due` from cron (§2.4).

### 1.3 The ERP login (Innova IT)

Ask Innova IT for a **SELECT-only login** on the ERP (NTS Business on SQL Server, most likely) and
the Cyberplan views, reachable from the data machine, with TLS if they offer it. SQL Server has no
read-only session switch the driver can set, so Settings asks the admin to confirm the login is
SELECT-only ("The login can only read"); without it the export refuses to run
(`readonly_login_unconfirmed`). "Test connection" works without it.

### 1.4 The Google OAuth client (Google Cloud console)

1. In a Google Cloud project of Innova (or a new one), enable the **Gmail API**.
2. OAuth consent screen: user type **Internal** (Workspace) if possible; add the scope
   `https://www.googleapis.com/auth/gmail.readonly` only. (An **External** app left in "Testing"
   gets refresh tokens that expire after 7 days: the listener then fails with `invalid_grant` and
   Gmail must be connected again.)
3. Credentials > Create credentials > **OAuth client ID** > type **Web application**.
4. **Authorized redirect URI**: copy it from Settings > Connections > Gmail (the field
   "Redirect URI"). It is `<the web app's address>/api/connections/gmail/callback`, e.g.
   `http://localhost:3100/api/connections/gmail/callback` in `make dev`. Google accepts `http` only
   for `localhost`; anything else needs `https`.
5. Copy the client ID and the client secret into Settings > Connections > Gmail and press
   "Save connection", then "Connect Gmail" and sign in with the mailbox to read (the purchasing
   mailbox). Google shows the read-only permission; accept.

The connected address is shown in Settings only (never logged or audited). "Disconnect" revokes
the grant at Google and deletes the refresh token; the client ID and secret stay.

## 2. How it works

### 2.1 What is stored

| Table | Row | What |
|---|---|---|
| `connections` | `erp_db` | `config`: engine, host, port, database, login name, TLS, read-only confirmation, output folder, schedule. `secret`: the password (Fernet). `status`, `last_tested_at`, `last_error_class` |
| `connections` | `gmail` | `config`: client ID, redirect URI, connected account, connected_at, history id, last sync. `secret`: client secret and refresh token (Fernet) |
| `connection_oauth_state` | one per pending consent | SHA-256 of the `state`, the admin's user id, the PKCE verifier (Fernet), expiry (10 minutes); deleted by the callback |
| `jobs` | kind `erp_export` | one row per export run: status, rows per table, unmapped tables, error class |
| `audit_log` | entity `connection` | every save, test, export, consent start, connect and disconnect: who, which connection, outcome, the names of the changed fields; never a value |

`innova_app` (the API's database role) has SELECT/INSERT/UPDATE on `connections` and
SELECT/INSERT/DELETE on `connection_oauth_state` (migration 0007).

**Write-only secrets.** The API never returns a secret: Settings shows "•••• saved" and a Replace
button. A save without a new secret keeps the saved one. Errors are stored and shown as an error
class (`psycopg.OperationalError`, `timeout`, `driver_missing`, `invalid_grant`, ...), never a
driver or Google message, which can carry a host, a user or an address.

### 2.2 Admin API (agent, `api/connections.py`; web `/api/ui/admin/connections/*`)

| Agent route | What |
|---|---|
| `GET /ui/admin/connections` | both connections, `configured` (key set) |
| `PUT /ui/admin/connections/erp` | ERP settings, `password` write-only |
| `POST /ui/admin/connections/erp/test` | connect (5 s timeout), read-only session where possible, guarded `SELECT 1` |
| `POST /ui/admin/connections/erp/export` | queue a run, executed in the background; 409 while one runs |
| `PUT /ui/admin/connections/gmail` | client ID, redirect URI, `client_secret` write-only |
| `POST /ui/admin/connections/gmail/start` | Google's consent URL + state |
| `POST /ui/admin/connections/gmail/callback` | trade the code (state checked) |
| `POST /ui/admin/connections/gmail/disconnect` | revoke at Google, delete the refresh token |

All need `manage_users` (admin). The web adds the session, Origin and capability checks
(`uiRoute`).

### 2.3 Gmail OAuth flow

1. "Connect Gmail" → web `POST /api/ui/admin/connections/gmail/start` → agent stores the state's
   hash, the admin's id and the encrypted PKCE verifier, and returns Google's URL with
   `scope=gmail.readonly`, `access_type=offline`, `prompt=consent`, `code_challenge` (S256) and the
   `state`. The web keeps the state in an http-only, SameSite=Lax cookie scoped to the callback
   path, and gives the browser only the URL.
2. Google redirects to `GET /api/connections/gmail/callback?code&state` (a Next route handler). It
   checks the session (admin), that `state` equals the cookie (constant-time), and passes code and
   state to the agent with the admin's id.
3. The agent deletes the pending state (single use, committed first), refuses another admin's or an
   expired state, trades the code with the verifier, and refuses (and revokes) a grant that holds
   anything but `gmail.readonly` or no refresh token. It reads the profile (address, history id),
   stores the refresh token encrypted and marks the connection connected.
4. The browser lands on `/ui#/settings?gmail=connected` (or `denied`, `state`, `error`).

Plain `httpx`, no Google client library. No send, modify or compose scope, no SMTP.

### 2.4 ERP export job

- **Table map** `system/agent/config/erp_export_map.yaml` (`ERP_EXPORT_MAP` overrides the path):
  one entry per contract table: `view`, `sql` (one SELECT/WITH, checked by `sqlguard`), `pipeline`
  (delay events, risk scores, email ids ...: carried from the export folder's `current` package),
  or `todo`. **Today every ERP table is `todo`**: the real view and column names are not known in
  the repo and are not guessed. A run then stops before connecting and reports the unmapped tables
  by name (Settings: "Not mapped yet ...").
- **Run:** check the map, the settings, the output folder (inside `ERP_EXPORT_ROOT`, machine lock:
  the package is real data); open the source read-only (SELECT-only login, `SET TRANSACTION READ
  ONLY` on Postgres, every statement through the guard, rolled back); read each mapped table into
  the contract schema; write `<output>/packages/<run_id>/contract/*.parquet + MANIFEST.json`
  (`source: erp-export`, `synthetic: false`); run the contract check; switch `<output>/current` to
  it atomically; keep 7 packages. Without a `current` holding the pipeline tables the package is
  written but `current` stays (`incomplete`).
- **Schedule** (Europe/Rome): every hour on the hour inside the window (default 07:00-19:00) and a
  daily full run (default 02:00). Both are the same full export until incremental queries exist.
  Cron on the data machine, every 5 minutes:
  `cd system/agent && uv run innova-agent connections export --if-due`
- **Point the app at it:** `DATA_DIR=<output>/current` (as for the nightly), `make reload-data`.

### 2.5 Gmail as a mail source

`innova-agent listen --source gmail --root LISTENER_ROOT [--since YYYY-MM-DD] [--triage-only]`
reads the connected account: the first poll lists the mail received since `--since` (else from the
stored history id, i.e. from the connection on), then follows `users.history.list`; each message is
fetched as raw RFC 822 (`format=raw`, attachments included), so triage, the delay pipeline and the
confirmations reader run unchanged. Drafts, spam and trash are left out. Each poll stores the new
history id and the sync time (Settings shows "Last sync"). Mail from Gmail always counts as real
(machine lock on the listener root). Messages are processed in memory and stored only where the
listener already stores mail (its root, outside the repo).

## 3. Tests and what is not tested against real systems

- Everything Google is mocked (`httpx.MockTransport`); the conftest guard fails any real call to
  `accounts.google.com`, `oauth2.googleapis.com` or `gmail.googleapis.com`.
- The ERP is the test Postgres playing the source (a schema filled with the generated fixtures):
  probe, export, read-only guard, contract mismatch. SQL Server (pymssql) is not tested against a
  real server; only the URL, the driver-missing path and the read-only confirmation are.
- Not tried for real: the Google consent screen, a real refresh token, Gmail history paging on a
  large mailbox, a SQL Server login, TLS to SQL Server (`encryption=require`, FreeTDS).
