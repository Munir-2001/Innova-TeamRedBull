# Connections: the ERP database and Gmail (Settings > Connections)

Owner's decision of 28 Nov 2026 (decisions.md): the ERP database is configured from the UI and
used only by the export job; Gmail is connected through Google OAuth with read-only access to all
mail. Both are set up by an admin in **Settings > Connections**. The engine, the API and the UI keep
reading only the local package (`DATA_DIR`), exactly as before.

**Mail without OAuth (2 Dec 2026):** the listener can also read the mailbox over IMAP with an app
password (`LISTENER_SOURCE=imap`, `IMAP_*` in `.env`; `docs/reference/mail-listener.md` §3-4,
`deploy/windows/RUNBOOK.md` step 6). That route needs no Google Cloud project; its password lives
in `.env`, not in the encrypted `connections` table, and Settings does not show it.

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
  one entry per contract table: `build: raw`, `view`, `sql` (one SELECT/WITH, checked by
  `sqlguard`), `pipeline` (delay events, risk scores, email ids ...: carried from the export
  folder's `current` package), or `todo`. A `todo`, or a `build: raw` table whose raw table is
  `todo`, stops the run before connecting and is reported by name (Settings: "Not mapped yet ...").
- **Raw build (since 2 Dec 2026, every ERP table).** The map's `raw:` section names the views of
  Innova's production SQL Server (database `UNITN`, schema `innova`, read-only login):
  `testord movord testmag movmag artico distbas movdis tabcaum giacenze_20251231
  CYB_EXP_ORDER_NEW_HIS CYB_EXP_ORDER_MOD_HIS` (`CYB_EXP_CORDER_HIS` and `CYB_EXP_ORDER_BUY_HIS`
  exist and are not read: no contract table needs them). These are the tables the data machine's
  packages were built from. The job selects only the columns the build reads
  (`raw_build.RAW_COLUMNS`), streams them in chunks of 50,000 rows into a scratch DuckDB file inside
  the export folder (deleted after the run), turns every value into the text the data machine's
  `_clean` files hold, and runs the data machine's own SQL (`steps/s01_email_in/raw_build.py`:
  `build.py`, the prod_to_customer step, `export_contract_v3.py`, `build_stock_projection.py`). The
  Cyberplan history is cut at the run day (the data machine's export date).
- **Raw build settings** (`.env` only; a real code never goes in git):
  - `ERP_PRODUCTION_ACCOUNT`: the header account of internal production orders (the others are
    subcontracted). Empty = the account of most production order lines (the data machine's rule).
  - `ERP_COMPANY`: the company (`codditt`) to keep. Empty = the order, movement and stock tables
    must hold one company (else the run fails `raw_build_check`); the item and BOM tables are kept
    whole, as on the data machine.
  - `ERP_STOCK_ANCHOR`: the day the stock view's balance refers to. Empty = tried in order: the date
    in the view's name, the year end before it, the year end before the run day, the run day. An
    anchor is used only when the data machine's reconciliation passes on it (items created in the
    anchor's year: stock-view balance = their movements up to the anchor, every warehouse); none =
    `stock_projection` left out (stock unknown) with a warning in the run's result. On the data
    machine's copy the view named `20251231` reconciles at **2024-12-31**.
- **Stock for live use.** `giacenze_20251231` is a fixed-date snapshot: rolled forward through the
  movements it gives the stock up to the run day (dated by the day each movement was known), which
  is what the engine reads. **Ask Innova IT for a current-stock view** (and reserved / free stock,
  decisions.md 29 Nov); with it the map's `giacenze` entry changes and the anchor is the run day.
- **Parity with the data machine** (2 Dec 2026, its raw files, run day 2025-12-31, counts only;
  `scripts/check_raw_build_parity.py`): every row of every ERP table reproduced (po_lines 92,600;
  customer_lines 130,817; production_orders 92,771; production_components 4,309,920;
  supplier_item_leadtimes 3,941; prod_to_customer 80,930; mrp_pegging 63,380; mrp_moves 4,908;
  item_master 88,906; bom_header 36,639; bom_line 188,153; stock_projection 387,694 reconstructed
  rows), except `production_components.qty_issued`, which differs below 1e-9 in about 2,700 rows
  (the order of a floating-point sum). The anchor was found on its own (2024-12-31).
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
  probe, export, read-only guard, contract mismatch. The raw build runs on an invented raw ERP world
  (`tests/test_raw_build.py`, every derivation by hand) and end to end on the same world as typed
  Postgres tables (`test_the_raw_build_export_writes_a_checked_package`). SQL Server (pymssql) is not tested against a
  real server; only the URL, the driver-missing path and the read-only confirmation are.
- Not tried for real: the Google consent screen, a real refresh token, Gmail history paging on a
  large mailbox, a SQL Server login, TLS to SQL Server (`encryption=require`, FreeTDS).

## 4. Sign in with Google (web app login, owner's request of 2 Dec 2026)

Optional, next to the password login (which stays). Off unless a Google OAuth client is
configured: the downloaded client file at `AUTH_GOOGLE_CLIENT_FILE` (on Windows
`C:\innova\config\google.json`), or `AUTH_GOOGLE_ID` + `AUTH_GOOGLE_SECRET` in the web app's
environment (`config\web.env` on Windows, the root `.env` with Docker). The login page shows the
button only then.

**Who gets in.** Google only proves who the person is. The web app takes Google's **verified**
email (`email_verified` must be true), and the agent (`POST /auth/verify-google-user`, internal
token) maps it to an **active account an admin created** in Settings > Users. No account is ever
created by a Google login; an unknown, deactivated or unverified email gets the same generic
"cannot sign in here" (no hint whether the account exists). With `AUTH_GOOGLE_ALLOWED_DOMAINS`
(comma list, e.g. the company domain) the email's domain **and** Google's Workspace domain (`hd`)
must be in the list, so a personal Gmail account is refused. Every Google login is an audit row
`user.login` with `{"method": "google"}`; a refused one is `user.login_failed` (user id or
`unknown`, never the email). The session is the same as with a password (our user id and role),
so roles, supplier scoping and "deactivate" work unchanged.

**Google Cloud steps (free: no billing account, no card).** The "free trial / $300 credit" page
that asks for payment details is a different flow: skip it ("Ignora" / "Dismiss").

1. console.cloud.google.com, signed in with a company account: project picker > **New project**.
2. **APIs & Services > OAuth consent screen** (or **Google Auth Platform**): app name, support
   email, **Audience: Internal** (only the company's Google accounts). Scopes: the default
   `openid`, `email`, `profile` are enough (no Gmail scope for sign-in).
3. **Clients > Create client > Web application**. **Authorized redirect URIs**:
   - `http://localhost:3000/api/auth/callback/google` (signing in on the server itself)
   - `https://<public name>/api/auth/callback/google` once the app has an https name on a public
     domain. Google refuses private names such as `*.local` and plain `http` other than localhost,
     so from other PCs this needs a real name (e.g. under the company's public domain) and its
     certificate.
4. On the client's page click **Download JSON** and save it on the server as
   **`C:\innova\config\google.json`** (the path `AUTH_GOOGLE_CLIENT_FILE` in `config\web.env`
   names; install and update set that line). Then `Restart-Service innova-web` and check that the
   login page shows "Sign in with Google". The file is read when the web app starts; it must be a
   **Web application** client (`{"web": {"client_id", "client_secret", ...}}`): a Desktop
   ("installed") client, a service-account key or a broken file leaves Google off with one warning
   line in `logs\innova-web.err.log` naming the problem (never a value). The next `update.ps1`
   gives the file the same ACL as `.env`. Alternatively set `AUTH_GOOGLE_ID` + `AUTH_GOOGLE_SECRET`
   by hand (they win over the file). `AUTH_GOOGLE_ALLOWED_DOMAINS` is optional.
5. Settings > Users: make sure each person's account email is the same as their Google address.

The login page's CSP allows `form-action` to `https://accounts.google.com` (that page only).
Tests: `system/agent/tests/test_api.py` (endpoint), `system/web/tests/unit/google-signin.test.ts`,
`auth-callbacks.test.ts` (callbacks), `login-google.test.ts`, `agent.test.ts`, `security-headers.test.ts`. Not
tried for real: a Google consent and callback (needs a client ID).
