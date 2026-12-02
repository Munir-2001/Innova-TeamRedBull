<#
.SYNOPSIS
  Installs Innova Supplier Follow-up natively on a Windows server, with IIS as the HTTPS front door.

.DESCRIPTION
  Idempotent: a re-run keeps the existing secrets (config\.env, web.env, migrate.env), resets the
  service account's random password (it is stored nowhere) and re-registers services and tasks.
  Steps: prerequisites -> folders and ACLs -> service account -> secrets -> Postgres roles and
  database -> release copy -> Python env -> migrations -> web build -> WinSW services -> scheduled
  tasks -> IIS site -> start and health check. See RUNBOOK.md.

  Nothing secret is printed or passed on a command line. The Postgres superuser password is asked
  for (secure prompt) and kept only in this process.

.EXAMPLE
  .\install.ps1 -HostName inn-analytics.example.local -CertThumbprint 0123ABCD... -InstallRoot D:\innova
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$HostName,
    [string]$CertThumbprint = '',
    [string]$InstallRoot = 'D:\innova',
    [string]$DataRoot = '',
    [string]$Source = '',
    [string]$PgBin = 'C:\Program Files\PostgreSQL\16\bin',
    [string]$PgService = 'postgresql-x64-16',
    [string]$PgHost = '127.0.0.1',
    [int]$PgPort = 5432,
    [string]$PgSuperUser = 'postgres',
    [string]$DbName = 'innova',
    [string]$DbOwner = 'innova',
    [string]$ServiceAccount = 'innova-svc',
    [string]$WinSWPath = '',
    [string]$NightlyAt = '03:00',
    [string]$BackupAt = '01:30',
    [int]$BackupKeepDays = 14,
    [int]$LogKeepDays = 30,
    [switch]$SkipIis
)

. (Join-Path $PSScriptRoot 'lib\common.ps1')
Assert-Admin

if (-not $DataRoot) { $DataRoot = Join-Path $InstallRoot 'data' }
if (-not $Source) { $Source = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path }
foreach ($name in @('DbName', 'DbOwner', 'ServiceAccount')) {
    if ((Get-Variable $name -ValueOnly) -notmatch '^[a-z][a-z0-9_-]{1,30}$') { throw "$name must be lower-case letters, digits, _ or -" }
}
$svcUser = "$env:COMPUTERNAME\$ServiceAccount"
$config = Join-Path $InstallRoot 'config'
$app = Join-Path $InstallRoot 'app'

# ---- 1. prerequisites ---------------------------------------------------------------------------------
Write-Step 'Checking prerequisites'
$missing = @()
if ($PSVersionTable.PSVersion.Major -lt 5) { $missing += 'Windows PowerShell 5.1 or PowerShell 7' }
foreach ($exe in @('psql.exe', 'pg_dump.exe', 'pg_restore.exe')) {
    if (-not (Test-Path -LiteralPath (Join-Path $PgBin $exe))) { $missing += "PostgreSQL 16 client ($PgBin\$exe)" }
}
if (-not (Get-Service -Name $PgService -ErrorAction SilentlyContinue)) { $missing += "PostgreSQL 16 service '$PgService'" }
if (-not (Test-Command 'uv')) { $missing += 'uv (https://docs.astral.sh/uv/, on PATH for all users)' }
if (-not (Test-Command 'node')) {
    $missing += 'Node.js 24 LTS (or 22 LTS)'
} else {
    $major = [int]((& node --version).TrimStart('v').Split('.')[0])
    if ($major -lt 22) { $missing += "Node.js 22 or newer (found $major)" }
}
if (-not (Test-Command 'corepack')) { $missing += 'corepack (ships with Node.js 22/24)' }
if (-not $SkipIis) {
    if (-not (Get-Service -Name 'W3SVC' -ErrorAction SilentlyContinue)) { $missing += 'IIS (Web-Server role)' }
    else {
        Import-Module WebAdministration
        $modules = (Get-WebGlobalModule).Name
        if ($modules -notcontains 'RewriteModule') { $missing += 'IIS URL Rewrite 2.1' }
        if ($modules -notcontains 'ApplicationRequestRouting') { $missing += 'IIS Application Request Routing 3.0' }
    }
}
if ($missing.Count -gt 0) { throw ("Missing prerequisites:`n  - " + ($missing -join "`n  - ") + "`nSee RUNBOOK.md, step 1.") }
if ($CertThumbprint -and -not (Test-Path ("Cert:\LocalMachine\My\" + $CertThumbprint))) {
    throw "Certificate $CertThumbprint not found in Cert:\LocalMachine\My (import it first, RUNBOOK.md step 2)."
}

# ---- 2. service account (local, low privilege, no interactive logon) -----------------------------------
Write-Step "Service account $svcUser"
$plain = 'Aa1!' + (New-HexSecret 24)  # meets complexity rules; never stored, reset on every run
$secure = ConvertTo-SecureString $plain -AsPlainText -Force
if (Get-LocalUser -Name $ServiceAccount -ErrorAction SilentlyContinue) {
    Set-LocalUser -Name $ServiceAccount -Password $secure -PasswordNeverExpires $true
} else {
    New-LocalUser -Name $ServiceAccount -Password $secure -PasswordNeverExpires -UserMayNotChangePassword `
        -AccountNeverExpires -Description 'Innova Supplier Follow-up services and jobs' | Out-Null
}
Grant-UserRight $svcUser 'SeServiceLogonRight'
Grant-UserRight $svcUser 'SeBatchLogonRight'
Grant-UserRight $svcUser 'SeDenyInteractiveLogonRight'
Grant-UserRight $svcUser 'SeDenyRemoteInteractiveLogonRight'

# ---- 3. folders and ACLs ----------------------------------------------------------------------------------
Write-Step "Folders under $InstallRoot (data: $DataRoot)"
foreach ($d in @($InstallRoot, $app, $config, (Join-Path $InstallRoot 'logs'), (Join-Path $InstallRoot 'system-logs'), (Join-Path $InstallRoot 'backups'),
                 (Join-Path $InstallRoot 'tools'), (Join-Path $InstallRoot 'services'), (Join-Path $InstallRoot 'iis'),
                 $DataRoot, (Join-Path $DataRoot 'live'), (Join-Path $DataRoot 'stores'), (Join-Path $DataRoot 'listener'))) {
    # a re-run must not follow a junction the service account planted in a folder it can modify
    if ($d.StartsWith($InstallRoot)) { Assert-NoReparsePoint $d $InstallRoot } elseif (Test-ReparsePoint $d) { throw "refused: $d is a junction or symbolic link" }
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}
Set-RestrictedAcl -Path $InstallRoot -Read @($svcUser)            # app, tools, services: read + run
Set-RestrictedAcl -Path $config -Read @($svcUser)                 # .env, web.env: read only
Set-RestrictedAcl -Path (Join-Path $InstallRoot 'logs') -Modify @($svcUser)
Set-RestrictedAcl -Path (Join-Path $InstallRoot 'backups')       # Administrators and SYSTEM only
Set-RestrictedAcl -Path (Join-Path $InstallRoot 'system-logs')   # SYSTEM jobs' logs: no service-account grant
Set-RestrictedAcl -Path $DataRoot -Modify @($svcUser)             # packages, stores, listener
# iis\ gets its ACL in step 9, once the app pool identity exists

# ---- 4. secrets: generated once, then kept -----------------------------------------------------------------
Write-Step 'Settings and secrets (config\.env, web.env, migrate.env)'
$envFile = Join-Path $config '.env'
$webEnv = Join-Path $config 'web.env'
$migrateEnv = Join-Path $config 'migrate.env'
if (Test-Path -LiteralPath $migrateEnv) {
    $m = Read-EnvFile $migrateEnv
    $ownerPw = $m['DB_OWNER_PASSWORD']; $appPw = $m['APP_DB_PASSWORD']
    Write-Host 'migrate.env exists: keeping its passwords'
} elseif (Test-Path -LiteralPath $envFile) {
    throw "$envFile exists but $migrateEnv does not: new database passwords would not match .env. Restore migrate.env, or move .env away to start over."
} else {
    $ownerPw = New-HexSecret 24; $appPw = New-HexSecret 24
    $text = "# Administrators and SYSTEM only. The database owner (migrations, backups) and the app role.`n" +
            "DATABASE_URL=postgresql+psycopg://${DbOwner}:${ownerPw}@${PgHost}:${PgPort}/${DbName}`n" +
            "DB_OWNER_PASSWORD=$ownerPw`nAPP_DB_PASSWORD=$appPw`n"
    Write-Utf8File $migrateEnv $text
}
Set-RestrictedAcl -Path $migrateEnv  # not readable by the service account

if (Test-Path -LiteralPath $envFile) {
    $token = (Read-EnvFile $envFile)['INTERNAL_API_TOKEN']
    Write-Host '.env exists: left as is (compare it with env.template after an update)'
} else {
    $token = New-HexSecret 32
    $tpl = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'env.template'))
    $tpl = $tpl.Replace('__DATA_ROOT__', $DataRoot).Replace('__APP_DB_PASSWORD__', $appPw).Replace('__DB_NAME__', $DbName)
    $tpl = $tpl.Replace('__INTERNAL_API_TOKEN__', $token).Replace('__CONNECTIONS_KEY__', (New-FernetKey))
    $tpl = $tpl.Replace('127.0.0.1:5432', "${PgHost}:${PgPort}")
    Write-Utf8File $envFile $tpl
}
if (-not (Test-Path -LiteralPath $webEnv)) {
    $tpl = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'web.env.template'))
    $tpl = $tpl.Replace('__INTERNAL_API_TOKEN__', $token).Replace('__AUTH_SECRET__', (New-Base64Secret 32))
    $tpl = $tpl.Replace('__CONFIG_DIR__', $config)
    Write-Utf8File $webEnv $tpl
}
foreach ($f in @($envFile, $webEnv)) { Set-RestrictedAcl -Path $f -Read @($svcUser) }
Set-GoogleClientFile $InstallRoot $svcUser

# ---- 5. Postgres: localhost only, owner role, database, app role ------------------------------------------
Write-Step "Postgres: database '$DbName', owner '$DbOwner', app role 'innova_app'"
$superPw = Read-Host -AsSecureString "Password of the Postgres superuser '$PgSuperUser'"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($superPw)
try { $superPlain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
$psql = Join-Path $PgBin 'psql.exe'
$pg = @{ PGPASSWORD = $superPlain; PGCLIENTENCODING = 'UTF8' }
$pgArgs = @('--host', $PgHost, '--port', [string]$PgPort, '--username', $PgSuperUser, '--no-psqlrc', '--set', 'ON_ERROR_STOP=1', '--quiet')
$listen = Invoke-Native -FilePath $psql -Arguments ($pgArgs + @('--dbname', 'postgres', '--tuples-only', '--no-align', '--command', 'SHOW listen_addresses')) -Env $pg
if (([string]$listen).Trim() -notin @('localhost', '127.0.0.1')) {
    Write-Host "listen_addresses is '$(([string]$listen).Trim())': setting it to localhost and restarting $PgService"
    Invoke-Native -FilePath $psql -Arguments ($pgArgs + @('--dbname', 'postgres', '--command', "ALTER SYSTEM SET listen_addresses = 'localhost'")) -Env $pg
    Restart-Service -Name $PgService -Force
    Start-Sleep -Seconds 5
}
# Passwords are random hex, so quoting them in SQL is safe; the SQL goes through stdin, not argv.
$sql = @"
SELECT format('CREATE ROLE %I LOGIN', '$DbOwner') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$DbOwner')
\gexec
ALTER ROLE "$DbOwner" LOGIN PASSWORD '$ownerPw';
SELECT format('CREATE DATABASE %I OWNER %I TEMPLATE template0 ENCODING ''UTF8''', '$DbName', '$DbOwner') WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '$DbName')
\gexec
SELECT 'CREATE ROLE innova_app NOLOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'innova_app')
\gexec
ALTER ROLE innova_app LOGIN PASSWORD '$appPw';
REVOKE ALL ON DATABASE "$DbName" FROM PUBLIC;
GRANT CONNECT ON DATABASE "$DbName" TO "$DbOwner", innova_app;
"@
Invoke-Native -FilePath $psql -Arguments ($pgArgs + @('--dbname', 'postgres')) -Env $pg -InputText $sql
$superPlain = $null; $pg = $null

# ---- 6. release, Python env, migrations, web build -------------------------------------------------------
# A re-run finds the services running: they hold app\ (the web's .next\standalone, the .venv), so the copy,
# uv sync and the web build would fail with EBUSY. Step 10 starts them again.
Stop-InnovaServices
Write-Step "Copying the release from $Source"
if ((Resolve-Path $Source).Path.TrimEnd('\') -ne $app.TrimEnd('\')) { Copy-Release $Source $app }
Write-Step 'Python 3.12 and the agent environment (uv sync)'
Install-PythonEnv $InstallRoot
Write-Step 'Database migrations (alembic upgrade head, as the owner)'
Invoke-Migrations $InstallRoot
Write-Step 'Building system/ui and the web app (Next standalone)'
Build-Web $InstallRoot

# ---- 7. services (WinSW) ------------------------------------------------------------------------------------
Write-Step "Services (WinSW $script:WinSWVersion, verified by SHA256)"
$svcDir = Join-Path $InstallRoot 'services'
$winsw = Join-Path (Join-Path $InstallRoot 'tools') 'WinSW-x64.exe'
Get-VerifiedWinSW $winsw $WinSWPath
$nodeExe = (Get-Command node).Source
# the listener is installed Manual; keep it Automatic on a re-run once the owner has turned it on
$listener = Get-Service -Name 'innova-listener' -ErrorAction SilentlyContinue
$listenerAuto = $null -ne $listener -and $listener.StartType -eq 'Automatic'
Stop-InnovaServices
foreach ($id in $script:Services) {
    $exe = Join-Path $svcDir "$id.exe"
    $xml = Join-Path $svcDir "$id.xml"
    if (Get-Service -Name $id -ErrorAction SilentlyContinue) { Invoke-Native -FilePath $exe -Arguments @('uninstall') }
    Copy-Item -LiteralPath $winsw -Destination $exe -Force
    $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot "services\$id.xml"))
    $text = $text.Replace('__INSTALL_ROOT__', $InstallRoot).Replace('__DATA_ROOT__', $DataRoot)
    $text = $text.Replace('__NODE_EXE__', $nodeExe).Replace('__PG_SERVICE__', $PgService)
    Write-Utf8File $xml $text
    Invoke-Native -FilePath $exe -Arguments @('install')
    # the logon is set here, not in the XML, so the password is never written to disk
    $svc = Get-CimInstance -ClassName Win32_Service -Filter "Name='$id'"
    $r = Invoke-CimMethod -InputObject $svc -MethodName Change -Arguments @{ StartName = ".\$ServiceAccount"; StartPassword = $plain }
    if ($r.ReturnValue -ne 0) { throw "setting the logon of $id failed (Win32_Service.Change returned $($r.ReturnValue))" }
}

# ---- 8. scheduled tasks ---------------------------------------------------------------------------------------
Write-Step 'Scheduled tasks (\Innova\)'
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$runner = Join-Path $app 'deploy\windows\jobs\run-job.ps1'
function New-JobAction([string]$Job, [int]$Keep) {
    $arg = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$runner`" -Job $Job -InstallRoot `"$InstallRoot`" -KeepDays $Keep"
    return New-ScheduledTaskAction -Execute $ps -Argument $arg -WorkingDirectory $config
}
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$defs = @(
    @{ Name = 'innova-erp-export'; Job = 'export'; Trigger = $every5; Limit = 1; System = $false; Keep = 0; Text = 'ERP export when a schedule slot is due (Settings > Connections)' },
    @{ Name = 'innova-nightly'; Job = 'nightly'; Trigger = (New-ScheduledTaskTrigger -Daily -At $NightlyAt); Limit = 6; System = $false; Keep = 0; Text = 'Nightly (extract, events, score, confirmations check), then confirmations auto-record' },
    @{ Name = 'innova-db-backup'; Job = 'backup'; Trigger = (New-ScheduledTaskTrigger -Daily -At $BackupAt); Limit = 2; System = $true; Keep = $BackupKeepDays; Text = "pg_dump of $DbName, kept $BackupKeepDays days" },
    # least privilege: the cleanup deletes only the service account's own logs, so it runs as that account
    @{ Name = 'innova-log-cleanup'; Job = 'cleanup'; Trigger = (New-ScheduledTaskTrigger -Daily -At '05:00'); Limit = 1; System = $false; Keep = $LogKeepDays; Text = "Deletes logs older than $LogKeepDays days" }
)
foreach ($d in $defs) {
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours $d.Limit)
    $action = New-JobAction $d.Job $d.Keep
    $existing = Get-ScheduledTask -TaskPath $script:TaskFolder -TaskName $d.Name -ErrorAction SilentlyContinue
    if ($existing) { Unregister-ScheduledTask -TaskPath $script:TaskFolder -TaskName $d.Name -Confirm:$false }
    if ($d.System) {
        $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -LogonType ServiceAccount -RunLevel Highest
        Register-ScheduledTask -TaskPath $script:TaskFolder -TaskName $d.Name -Description $d.Text -Action $action -Trigger $d.Trigger -Settings $settings -Principal $principal | Out-Null
    } else {
        Register-ScheduledTask -TaskPath $script:TaskFolder -TaskName $d.Name -Description $d.Text -Action $action -Trigger $d.Trigger -Settings $settings -User $svcUser -Password $plain | Out-Null
    }
}
$plain = $null; $secure = $null

# ---- 9. IIS -------------------------------------------------------------------------------------------------------
if (-not $SkipIis) {
    Write-Step "IIS site 'innova' for $HostName"
    Import-Module WebAdministration
    $apphost = 'MACHINE/WEBROOT/APPHOST'
    Set-WebConfigurationProperty -PSPath $apphost -Filter 'system.webServer/proxy' -Name 'enabled' -Value $true
    Set-WebConfigurationProperty -PSPath $apphost -Filter 'system.webServer/proxy' -Name 'preserveHostHeader' -Value $true
    Set-WebConfigurationProperty -PSPath $apphost -Filter 'system.webServer/proxy' -Name 'reverseRewriteHostInResponseHeaders' -Value $false
    Set-WebConfigurationProperty -PSPath $apphost -Filter 'system.webServer/proxy' -Name 'includePortInXForwardedFor' -Value $false
    Set-WebConfigurationProperty -PSPath $apphost -Filter 'system.webServer/proxy' -Name 'timeout' -Value '00:02:00'
    $allowed = @(Get-WebConfiguration -PSPath $apphost -Filter 'system.webServer/rewrite/allowedServerVariables/add' | ForEach-Object { $_.name })
    foreach ($v in @('HTTP_X_FORWARDED_PROTO', 'HTTP_X_FORWARDED_HOST')) {
        if ($allowed -notcontains $v) {
            Add-WebConfigurationProperty -PSPath $apphost -Filter 'system.webServer/rewrite/allowedServerVariables' -Name '.' -Value @{ name = $v }
        }
    }
    $siteDir = Join-Path $InstallRoot 'iis'
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'iis\web.config') -Destination (Join-Path $siteDir 'web.config') -Force
    if (-not (Test-Path 'IIS:\AppPools\innova')) { New-WebAppPool -Name 'innova' | Out-Null }
    Set-ItemProperty 'IIS:\AppPools\innova' -Name managedRuntimeVersion -Value ''
    Set-ItemProperty 'IIS:\AppPools\innova' -Name processModel.identityType -Value 'ApplicationPoolIdentity'
    if (-not (Get-Website -Name 'innova')) {
        New-Website -Name 'innova' -PhysicalPath $siteDir -ApplicationPool 'innova' -HostHeader $HostName -Port 80 | Out-Null
    }
    Set-RestrictedAcl -Path $siteDir -Read @('BUILTIN\IIS_IUSRS', 'IIS APPPOOL\innova')
    if ($CertThumbprint) {
        if (-not (Get-WebBinding -Name 'innova' -Protocol https -Port 443 -HostHeader $HostName)) {
            New-WebBinding -Name 'innova' -Protocol https -Port 443 -HostHeader $HostName -SslFlags 1
        }
        $sslPath = "IIS:\SslBindings\!443!$HostName"
        if (Test-Path $sslPath) { Remove-Item $sslPath }  # a re-run may bring a renewed certificate
        $binding = Get-WebBinding -Name 'innova' -Protocol https -Port 443 -HostHeader $HostName
        $binding.AddSslCertificate($CertThumbprint, 'My')
    } else {
        Write-Warning 'No -CertThumbprint: the site has only an HTTP binding, which redirects to HTTPS. Add the certificate (RUNBOOK.md step 2) and run install.ps1 again.'
    }
    Start-Website -Name 'innova' -ErrorAction SilentlyContinue
}

# ---- 10. install.json, start, health ---------------------------------------------------------------------------
$info = [ordered]@{
    InstallRoot = $InstallRoot; DataRoot = $DataRoot; HostName = $HostName; PgBin = $PgBin; PgService = $PgService
    PgHost = $PgHost; PgPort = $PgPort; DbName = $DbName; DbOwner = $DbOwner; ServiceAccount = $ServiceAccount
    WinSW = $script:WinSWVersion; InstalledAt = (Get-Date).ToString('s')
}
Write-Utf8File (Join-Path $config 'install.json') ($info | ConvertTo-Json)

Write-Step 'Starting innova-api and innova-web (the listener starts after Gmail is connected)'
if ($listenerAuto) { Set-Service -Name 'innova-listener' -StartupType Automatic }
Start-InnovaServices -WithListener:$listenerAuto
Test-ApiHealth
Wait-Http 'http://127.0.0.1:3000/login' 120 | Out-Null
Write-Host 'web: login page answers on 127.0.0.1:3000' -ForegroundColor Green
if (-not $SkipIis -and $CertThumbprint) {
    Wait-Http ("https://$HostName/login") 60 | Out-Null
    Write-Host "IIS: https://$HostName/login answers" -ForegroundColor Green
}
Write-Host ''
Write-Host 'Done. Next: RUNBOOK.md step 5 (first admin user), then Settings > Connections.' -ForegroundColor Green
