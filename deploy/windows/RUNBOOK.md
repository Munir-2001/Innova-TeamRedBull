# Innova Supplier Follow-up on Windows Server (IIS front door)

For the owner of the server "inn-analytics". Runs natively: no Docker. IIS is the only thing reachable
from the network; Postgres, the API (port 8000) and the web app (port 3000) listen on 127.0.0.1.
Decision and reasons: `docs/reference/decisions.md`, 30 Nov 2026.

| Piece | Runs as | Where |
|---|---|---|
| IIS site `innova` (HTTPS, reverse proxy) | app pool `innova` | `D:\innova\iis\web.config` |
| `innova-web` (Next.js server) | service, `innova-svc` | 127.0.0.1:3000 |
| `innova-api` (FastAPI / uvicorn) | service, `innova-svc` | 127.0.0.1:8000 |
| `innova-listener` (mail, read-only: IMAP or Gmail) | service, `innova-svc` | |
| PostgreSQL 16 | its own service | 127.0.0.1:5432 |
| ERP export (every 5 min), nightly + auto-record, log cleanup | scheduled tasks `\Innova\`, `innova-svc` | |
| Database backup | scheduled task `\Innova\`, SYSTEM (reads `migrate.env`, writes `backups\`) | |

Folders (defaults; `install.ps1 -InstallRoot`):

| Folder | Holds | Access |
|---|---|---|
| `D:\innova\app` | the release (code, `.venv`, web build) | Administrators, SYSTEM; `innova-svc` read |
| `D:\innova\config` | `.env`, `web.env` (secrets), `install.json`, `nightly.yaml` | the same; `migrate.env` Administrators and SYSTEM only |
| `D:\innova\data` | `live\` packages and `current.txt`, `stores\`, `listener\` | `innova-svc` modify |
| `D:\innova\logs` | service logs, `jobs\<job>-<day>.log` | `innova-svc` modify |
| `D:\innova\system-logs` | the backup job's log (SYSTEM) | Administrators, SYSTEM only |
| `D:\innova\backups` | `pg_dump` files | Administrators, SYSTEM only |

These ACLs replace the `chmod 600/700` of Linux (a no-op on Windows): `install.ps1` turns inheritance
off and grants only the accounts above. Check one with `icacls D:\innova\config\.env`.

## 1. Install the prerequisites (once)

Windows Server 2019 or 2022, an administrator account, internet access for the install (PyPI, npm,
python.org builds through uv, GitHub). Check each download: Microsoft and EDB installers are signed
(`Get-AuthenticodeSignature <file>` must say `Valid`); for the others compare
`Get-FileHash <file> -Algorithm SHA256` with the checksum file published next to the download.

1. **IIS**: `Install-WindowsFeature Web-Server, Web-Mgmt-Console`.
2. **IIS URL Rewrite 2.1** (x64 MSI, iis.net/downloads/microsoft/url-rewrite).
3. **IIS Application Request Routing 3.0** (x64 MSI, iis.net/downloads/microsoft/application-request-routing).
4. **PostgreSQL 16** (latest 16.x, EDB Windows x86-64 installer, enterprisedb.com). Keep port 5432,
   note the `postgres` superuser password, skip Stack Builder. `install.ps1` sets
   `listen_addresses = 'localhost'`.
5. **Node.js 24 LTS** (x64 MSI, nodejs.org; check against `SHASUMS256.txt`). 24 is what the Docker
   image uses; 22 LTS also works. corepack ships with it and fetches pnpm 9.15.1 (`packageManager`).
6. **uv** (0.10 or newer; the Docker image uses 0.10): `uv-x86_64-pc-windows-msvc.zip` from
   github.com/astral-sh/uv/releases, checked against its `.sha256` file, unpacked to
   `C:\Program Files\uv`, that folder added to the **machine** PATH. No separate Python: uv installs
   Python 3.12 into `D:\innova\tools\python`.
7. **WinSW 2.12.0**: nothing to do. `install.ps1` downloads `WinSW-x64.exe` and refuses it unless its
   SHA256 is `05B82D46AD331CC16BDC00DE5C6332C1EF818DF8CEEFCD49C726553209B3A0DA`. Offline server:
   download it from github.com/winsw/winsw/releases/tag/v2.12.0 elsewhere and pass `-WinSWPath`.

Open a new elevated PowerShell after the installs, so PATH is fresh.

## 2. The HTTPS certificate

1. Get a certificate for the host name (e.g. `inn-analytics.<innova domain>`) from Innova IT, as a
   `.pfx` with its private key.
2. `Import-PfxCertificate -FilePath <file>.pfx -CertStoreLocation Cert:\LocalMachine\My -Password (Read-Host -AsSecureString)`
3. Note the thumbprint: `Get-ChildItem Cert:\LocalMachine\My | Format-List Subject, Thumbprint, NotAfter`.
4. DNS: the host name points at this server (ask IT).

## 3. Get the release onto the server

On a team laptop: `git archive --format zip -o innova-<commit>.zip <commit>` (code only, no data).
Copy the zip over the remote-desktop session, then on the server:

```powershell
Expand-Archive innova-<commit>.zip -DestinationPath D:\innova-incoming\<commit>
Get-ChildItem -Recurse D:\innova-incoming\<commit> | Unblock-File
```

## 4. Install

```powershell
cd D:\innova-incoming\<commit>\deploy\windows
.\install.ps1 -HostName inn-analytics.<domain> -CertThumbprint <thumbprint> -InstallRoot D:\innova
```

It asks once for the `postgres` superuser password. It then: creates `innova-svc` (random password,
stored nowhere, no interactive logon), the folders and ACLs, `config\.env` / `web.env` /
`migrate.env` with generated secrets, the database `innova` (owner `innova`) and the role
`innova_app`, runs `uv sync`, `alembic upgrade head`, builds the UI and the web app, registers the
services and tasks, sets up IIS and checks `/health` and the login page. Re-running it is safe: the
secrets are kept, services and tasks are re-registered.

Optional before or after: in `D:\innova\config\.env` fill the cloud LLM settings
(`CLOUD_LLM_CONSENT` = the NDA reference, `CLOUD_LLM_AGENTS`, `ANTHROPIC_API_KEY`,
`AGENT_*_PROVIDER=haiku`), then `Restart-Service innova-api`.

## 5. First admin user

```powershell
cd D:\innova\config
$env:PYTHONUTF8 = '1'
D:\innova\app\system\agent\.venv\Scripts\innova-agent.exe create-user --email <email> --name "<Your Name>" --role admin
```

It asks for a password (12+ characters). Then open `https://inn-analytics.<domain>/` and sign in.

## 6. Connections (Settings > Connections, as admin)

Details: `docs/reference/connections.md`.

1. **ERP**: host, port, database, the SELECT-only login from Innova IT, tick "The login can only
   read", **output folder `D:\innova\data\live`** (it must lie inside `ERP_EXPORT_ROOT` =
   `D:\innova\data`). "Test connection". The `innova-erp-export` task runs the export when a slot is
   due; "Run export now" also works. The table map (`system/agent/config/erp_export_map.yaml`) reads
   the raw views of database `UNITN`, schema `innova`, and builds the package with the data
   machine's own SQL (`docs/reference/connections.md` §2.4). Optional in `config\.env`:
   `ERP_PRODUCTION_ACCOUNT`, `ERP_COMPANY`, `ERP_STOCK_ANCHOR`. The run's result lists any warning
   (e.g. the stock left out because no anchor reconciled). The scratch database of a run lives in
   the output folder and needs free disk of a few times the movement table.
2. **Mail, IMAP with an app password** (`LISTENER_SOURCE=imap`, the template's default): on the
   mailbox's Google account turn on 2-Step Verification, create an app password at
   `myaccount.google.com/apppasswords` (the Workspace admin must allow app passwords and IMAP), and
   put it in `D:\innova\config\.env`:

   ```
   LISTENER_SOURCE=imap
   IMAP_USER=<the mailbox address>
   IMAP_PASSWORD=<the 16-letter app password>
   ```

   The listener only reads: it opens the folder with EXAMINE and fetches with `BODY.PEEK[]`, so
   no message is marked read, moved or deleted. It needs outbound TCP 993 to `imap.gmail.com`.
   Its last UID is kept in `D:\innova\data\listener\imap_state.json`.
   **Or Gmail with OAuth** (`LISTENER_SOURCE=gmail`): in the Google Cloud console create the OAuth
   client (type Web application) with the **redirect URI
   `https://inn-analytics.<domain>/api/connections/gmail/callback`** (copy it from the Settings
   field; Google needs https for anything but localhost). Paste client ID and secret, "Save
   connection", "Connect Gmail", sign in with the purchasing mailbox.
3. **Listener**: first a sorting-only run on the last 7 days (stores and sorts the mail; no AI
   reading, nothing on Today), check its counts, then the full run and the service. The service
   reads `LISTENER_SOURCE`; after an update from a release where it ran `--source gmail`, add
   `LISTENER_SOURCE` to `config\.env` first (`update.ps1` refreshes the service definition).

   ```powershell
   cd D:\innova\config
   $env:PYTHONUTF8 = '1'
   $since = (Get-Date).AddDays(-7).ToString('yyyy-MM-dd')
   D:\innova\app\system\agent\.venv\Scripts\innova-agent.exe listen --root D:\innova\data\listener --once --since $since --triage-only
   D:\innova\app\system\agent\.venv\Scripts\innova-agent.exe listen --root D:\innova\data\listener --once --since $since
   Set-Service innova-listener -StartupType Automatic
   Start-Service innova-listener
   ```

   A refusal names a reason code only (`imap_not_configured`, `imap_auth_failed`,
   `imap_connect_failed`, `imap_folder_not_found`, `imap_connection_lost`), never the address or
   the password.
4. **Sign in with Google** (optional; the password login stays): in the Google Cloud console
   create an OAuth client of type **Web application** (no billing needed: skip the "free trial"
   page that asks for a card) with the redirect URI
   `http://localhost:3000/api/auth/callback/google` registered, click **Download JSON**, and save
   the file as **`D:\innova\config\google.json`** (`AUTH_GOOGLE_CLIENT_FILE` in `web.env` names
   it). Then:

   ```powershell
   Restart-Service innova-web
   ```

   Open the login page: it shows "Sign in with Google". If not, `logs\innova-web.err.log` has one
   line naming the problem (file missing, not a Web application client, ...). Only people with an
   account in **Settings > Users** whose email is their Google address get in. Google accepts that
   redirect only on the server itself (`http://localhost:3000`); for other PCs register
   `https://<public name>/api/auth/callback/google` once the app has an https name on a public
   domain. The next `update.ps1` gives `google.json` the same restricted access as `.env`.
   Details: `docs/reference/connections.md` section 4.

## 7. Nightly

1. Copy `system\config\nightly.example.yaml` to `D:\innova\config\nightly.yaml`.
2. Set `output_root: D:/innova/data/live` (forward slashes are fine in YAML), `stores.root:
   D:/innova/data/stores`, the `extract`, `score` and `confirmations` sections as in
   `docs/reference/nightly.md`. Leave out `export:`: the ERP export task builds the packages.
3. Test it once: `Start-ScheduledTask -TaskPath \Innova\ -TaskName innova-nightly`, then read
   `D:\innova\logs\jobs\nightly-<today>.log`.

The task runs at 03:00 (`-NightlyAt`); after a successful night it runs `confirmations auto-record`.

## 8. Checks

```powershell
Get-Service innova-*                                    # Running (listener after step 6)
Invoke-RestMethod http://127.0.0.1:8000/health          # db.ok = True
Get-NetTCPConnection -State Listen -LocalPort 3000,8000,5432 | Select LocalAddress, LocalPort   # 127.0.0.1 / ::1 only
Get-ScheduledTask -TaskPath \Innova\ | Get-ScheduledTaskInfo | Select TaskName, LastRunTime, LastTaskResult
D:\innova\app\system\agent\.venv\Scripts\innova-agent.exe whereami   # run in D:\innova\config
```

`whereami` shows `MACHINE silver` (MACHINE=server is read as silver: the data machine) and the
package behind `D:\innova\data\live\current`.

## 9. Daily operations

- Logs: `D:\innova\logs\innova-<service>.out.log` / `.err.log` (rolled at 10 MB, 10 kept) and
  `D:\innova\logs\jobs\<job>-<day>.log` (the backup: `D:\innova\system-logs\`). They hold counts and error classes, never data values.
- `current`: on Windows the package the app reads is named in `D:\innova\data\live\current.txt`
  (one line, `packages/<run>`). The export and the nightly switch it; the app follows on the next
  request, no restart. Seven packages are kept; one a reader still holds open is removed next time.
- To load a package by hand (e.g. a copy from the data machine): put it in
  `D:\innova\data\live\packages\<name>` and write the pointer:
  `[IO.File]::WriteAllText('D:\innova\data\live\current.txt', "packages/<name>`n")`.
- Restart one piece: `Restart-Service innova-api` (or `innova-web`, `innova-listener`).

## 10. Backups and restore

`innova-db-backup` (SYSTEM, 01:30) writes `D:\innova\backups\innova-<stamp>.dump` (`pg_dump -Fc`,
checked with `pg_restore --list`) and keeps 14 days. The backups hold personal data: copy them only to
storage covered by the NDA. The data folder (`D:\innova\data`) is rebuilt by the export and the
nightly, but back up `stores\` and `listener\` with the server backup too.

Restore (as administrator):

```powershell
Stop-Service innova-listener, innova-web, innova-api
$pw = (Get-Content D:\innova\config\migrate.env | Select-String '^DB_OWNER_PASSWORD=').ToString().Split('=',2)[1]
$env:PGPASSWORD = $pw
& 'C:\Program Files\PostgreSQL\16\bin\pg_restore.exe' --host 127.0.0.1 --username innova --dbname innova --clean --if-exists D:\innova\backups\<file>.dump
Remove-Item Env:\PGPASSWORD
Start-Service innova-api, innova-web, innova-listener
```

## 11. Update

```powershell
# the new release unpacked as in step 3
cd D:\innova-incoming\<new commit>\deploy\windows
.\update.ps1 -Source D:\innova-incoming\<new commit>
```

It backs up the database, pauses the tasks, stops the services, keeps the old release as
`D:\innova\app.prev`, installs the new one (uv sync, migrations, build), starts everything and checks
`/health`, the login page and IIS. A failure before the migrations rolls back by itself; after them it
stops and says so: restore the backup (step 10) before starting `app.prev`. After an update compare
`config\.env` with `deploy\windows\env.template` for new settings.

## 12. Uninstall

Run it from the release folder (not from `D:\innova\app`, which it deletes):
`.\uninstall.ps1 [-RemoveServiceAccount]`. It keeps the data, backups, config (with
`CONNECTIONS_KEY`), logs and the database.

## 13. Troubleshooting

| Symptom | Look at / do |
|---|---|
| A service stops at once | `D:\innova\logs\<service>.err.log` and `.wrapper.log` |
| The app says "contract package unavailable" | `whereami` in `D:\innova\config`; is there a `current.txt` naming an existing `packages\` folder? |
| IIS 502.3 | `innova-web` running? `Invoke-WebRequest http://127.0.0.1:3000/login` |
| Login works, every button says "forbidden" | IIS must send `X-Forwarded-Host`/`-Proto`: re-run `install.ps1` (allowedServerVariables, preserveHostHeader) |
| Gmail `invalid_grant` | the OAuth app is in "Testing" (7-day tokens) or the grant was revoked: connect Gmail again |
| Listener `imap_auth_failed` | wrong or revoked app password, or app passwords / IMAP not allowed for the account: create a new app password, update `IMAP_PASSWORD`, `Restart-Service innova-listener` |
| Listener `imap_connect_failed` | no outbound TCP 993 to `imap.gmail.com` from the server: ask IT |
| Task result 2 | nightly: `config\nightly.yaml` missing; auto-record: `CONFIRMATIONS_STORE` unset |
| DuckDB "could not set lock" | two writers on one store (e.g. a manual nightly while the task runs): wait, run again |
| `pnpm build` fails with `EPERM ... symlink` | the build uses hoisted `node_modules`; if it still fails, turn on Developer Mode during the build |
| `uv sync` fails offline | the server needs PyPI and python.org builds once per update, or a proxy (`HTTPS_PROXY`) |

## 14. Security notes

- **No privileged write through a planted link.** `innova-svc` can modify `logs\` and the data
  folder, so nothing that runs as SYSTEM or an administrator writes or deletes there: the backup
  (the only SYSTEM job) logs to `system-logs\` and writes `backups\`, both closed to `innova-svc`;
  the log cleanup runs as `innova-svc` itself. The scripts also refuse a path that passes through a
  junction or symbolic link, never recurse into one, and re-check each file before deleting it.
  Keep it that way when adding a job: decide per job whether it needs SYSTEM, and if so give it a
  folder `innova-svc` cannot modify.
- Only IIS is exposed. Allow inbound TCP 443 (and 80, which only redirects) in Windows Firewall; IIS
  setup adds the "World Wide Web Services" rules. Add no rule for 3000, 8000 or 5432.
- `pg_hba.conf` (`C:\Program Files\PostgreSQL\16\data`): keep only `host ... 127.0.0.1/32` and
  `::1/128` lines with `scram-sha-256`.
- `innova-svc` cannot log on interactively or by remote desktop; its password is random and stored
  nowhere (re-running `install.ps1` resets it).
- Secrets live only in `D:\innova\config` (ACL above). Never copy them into tickets or mail. To
  rotate one, edit the file by hand (`INTERNAL_API_TOKEN` is in both `.env` and `web.env`) and
  restart the services. A new `CONNECTIONS_KEY` means typing the ERP password again and reconnecting
  Gmail.
- The app never writes to the ERP and never sends email.
