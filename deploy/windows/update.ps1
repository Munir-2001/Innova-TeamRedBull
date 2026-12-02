<#
.SYNOPSIS
  Deploys a new release of Innova Supplier Follow-up on a server set up by install.ps1.

.DESCRIPTION
  1. Backs up the database (pg_dump, the backup job).   2. Pauses the export and nightly tasks and
  stops the services.   3. Moves app\ to app.prev\ and copies the new release into app\.
  4. uv sync, alembic upgrade head, builds the UI and the web app.   5. Starts the services and the
  tasks.   6. Health checks: /health on 127.0.0.1:8000, the login page on :3000 and through IIS.

  A failure before the migrations puts app.prev\ back and restarts the old release. A failure after
  them leaves the services stopped: the database may already have the new schema, so restore the
  backup first (RUNBOOK.md, "Restore") before starting the old release.

.EXAMPLE
  .\update.ps1 -Source D:\innova\incoming\Innova-TeamRedBull-<commit>
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Source,
    [string]$InstallRoot = 'D:\innova',
    [switch]$SkipBackup
)

. (Join-Path $PSScriptRoot 'lib\common.ps1')
Assert-Admin
$info = Get-InstallInfo $InstallRoot
$app = Join-Path $InstallRoot 'app'
$prev = Join-Path $InstallRoot 'app.prev'
$src = (Resolve-Path -LiteralPath $Source).Path
if ($src.TrimEnd('\') -eq $app.TrimEnd('\') -or $src.StartsWith($app + '\')) {
    throw '-Source must be a new release folder, not the installed app\ folder.'
}
$listenerWasRunning = (Get-Service -Name 'innova-listener' -ErrorAction SilentlyContinue).Status -eq 'Running'

if (-not $SkipBackup) {
    Write-Step 'Database backup'
    $runner = Join-Path $app 'deploy\windows\jobs\run-job.ps1'
    & $runner -Job backup -InstallRoot $InstallRoot -KeepDays 14
    if ($LASTEXITCODE -ne 0) { throw "backup failed (exit $LASTEXITCODE, see logs\jobs\backup-*.log); nothing was changed" }
}

Write-Step 'Pausing tasks and stopping services'
Set-InnovaTasksEnabled $false
Stop-InnovaServices

$stage = 'copy'
try {
    Write-Step "Release: $app -> app.prev, $src -> app"
    if (Test-Path -LiteralPath $prev) { Remove-Item -LiteralPath $prev -Recurse -Force }
    Rename-Item -LiteralPath $app -NewName 'app.prev'
    Copy-Release $src $app
    # the new app\ inherits the install root's ACL (Administrators, SYSTEM; service account read)
    Write-Step 'Python environment'
    Install-PythonEnv $InstallRoot
    $stage = 'migrate'
    Write-Step 'Database migrations'
    Invoke-Migrations $InstallRoot
    $stage = 'build'
    Write-Step 'Web build'
    Build-Web $InstallRoot
} catch {
    Write-Warning ("update failed at stage '{0}': {1}" -f $stage, $_.Exception.Message)
    if ($stage -eq 'copy' -and (Test-Path -LiteralPath $prev)) {
        Write-Warning 'Rolling back to app.prev (no migration ran).'
        if (Test-Path -LiteralPath $app) { Remove-Item -LiteralPath $app -Recurse -Force }
        Rename-Item -LiteralPath $prev -NewName 'app'
        Start-InnovaServices -WithListener:$listenerWasRunning
        Set-InnovaTasksEnabled $true
    } else {
        Write-Warning 'Services stay stopped. The schema may be new: restore the backup before starting app.prev (RUNBOOK.md, Restore).'
    }
    throw
}

Write-Step 'Service definitions (services\*.xml from the new release)'
# WinSW reads its XML at every start: the new release's arguments apply without reinstalling the
# services, so their logon (set by install.ps1, stored nowhere) is kept.
Update-ServiceXml $InstallRoot $info

Write-Step 'Sign in with Google (web.env line, google.json ACL)'
Set-GoogleClientFile $InstallRoot ("$env:COMPUTERNAME\" + $info.ServiceAccount)

Write-Step 'Starting services and tasks'
Start-InnovaServices -WithListener:$listenerWasRunning
Set-InnovaTasksEnabled $true
Test-ApiHealth
Wait-Http 'http://127.0.0.1:3000/login' 120 | Out-Null
Write-Host 'web: login page answers on 127.0.0.1:3000' -ForegroundColor Green
try {
    Wait-Http ("https://" + $info.HostName + "/login") 60 | Out-Null
    Write-Host ("IIS: https://" + $info.HostName + "/login answers") -ForegroundColor Green
} catch {
    Write-Warning ("IIS check failed: " + $_.Exception.Message)
}
Write-Host 'Update done. Compare config\.env with deploy\windows\env.template for new settings.' -ForegroundColor Green
