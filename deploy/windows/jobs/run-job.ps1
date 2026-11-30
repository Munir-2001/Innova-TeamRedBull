<#
.SYNOPSIS
  One scheduled job of Innova Supplier Follow-up (Task Scheduler runs this script; see install.ps1).

.DESCRIPTION
  export   innova-agent connections export --if-due   (every 5 min; the app's schedule decides)
  nightly  innova-agent nightly --config config\nightly.yaml, then confirmations auto-record
           (the confirmations check itself is the nightly's `confirmations` step)
  backup   pg_dump -Fc of the app database into backups\, keeps -KeepDays days (runs as SYSTEM:
           it reads migrate.env and writes backups\, both closed to the service account)
  cleanup  deletes logs\ files older than -KeepDays days (runs as the service account, which
           writes those logs; it has no rights it could misuse)

  Output: the service account's jobs log to <InstallRoot>\logs\jobs\<job>-<yyyy-MM-dd>.log; the
  backup (SYSTEM) logs to <InstallRoot>\system-logs\, a folder the service account cannot modify,
  so a junction planted in logs\ can never steer a SYSTEM write. Paths written or deleted with
  privileges are refused when they pass through a junction or symbolic link (lib\common.ps1).
  Logs hold counts and classes only (the app never prints data values). The exit code is the
  job's, so Task Scheduler's "Last Run Result" shows a failure.
#>
param(
    [Parameter(Mandatory)][ValidateSet('export', 'nightly', 'backup', 'cleanup')][string]$Job,
    [string]$InstallRoot = 'D:\innova',
    [int]$KeepDays = 14
)

. (Join-Path $PSScriptRoot '..\lib\common.ps1')

$config = Join-Path $InstallRoot 'config'
$agentExe = Join-Path $InstallRoot 'app\system\agent\.venv\Scripts\innova-agent.exe'
$systemJob = $Job -eq 'backup'
if ($systemJob) { $logDir = Join-Path $InstallRoot 'system-logs' } else { $logDir = Join-Path $InstallRoot 'logs\jobs' }
Assert-NoReparsePoint $logDir $InstallRoot
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
Assert-NoReparsePoint $logDir $InstallRoot
$log = Join-Path $logDir ('{0}-{1:yyyy-MM-dd}.log' -f $Job, (Get-Date))

function Write-Log([string]$Text) {
    Add-Content -LiteralPath $log -Value ('{0:yyyy-MM-dd HH:mm:ss} [{1}] {2}' -f (Get-Date), $Job, $Text) -Encoding UTF8
}

# Runs one program with the config folder as working directory (pydantic reads .env from there),
# appends its stdout and stderr to the day's log and returns its exit code.
function Invoke-Logged([string]$FilePath, [string[]]$Arguments, [hashtable]$Env = @{}) {
    # temp files in the job's own log folder, not a shared temp folder
    $stamp = [guid]::NewGuid().ToString('n')
    $out = Join-Path $logDir ".$stamp.out"
    $err = Join-Path $logDir ".$stamp.err"
    $saved = @{}
    foreach ($k in $Env.Keys) {
        $saved[$k] = [Environment]::GetEnvironmentVariable($k, 'Process')
        [Environment]::SetEnvironmentVariable($k, [string]$Env[$k], 'Process')
    }
    try {
        $quoted = $Arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
        Write-Log ('run: {0} {1}' -f (Split-Path $FilePath -Leaf), ($Arguments -join ' '))
        $p = Start-Process -FilePath $FilePath -ArgumentList $quoted -WorkingDirectory $config `
            -RedirectStandardOutput $out -RedirectStandardError $err -NoNewWindow -Wait -PassThru
        foreach ($f in @($out, $err)) {
            $text = Get-Content -LiteralPath $f -Raw -Encoding UTF8
            if ($text) { Add-Content -LiteralPath $log -Value $text.TrimEnd() -Encoding UTF8 }
        }
        Write-Log ('exit code {0}' -f $p.ExitCode)
        return $p.ExitCode
    } finally {
        foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k], 'Process') }
        Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue
    }
}

$py = @{ PYTHONUTF8 = '1'; PYTHONUNBUFFERED = '1' }
$code = 0
try {
    switch ($Job) {
        'export' {
            $code = Invoke-Logged $agentExe @('connections', 'export', '--if-due') $py
        }
        'nightly' {
            $nightly = Join-Path $config 'nightly.yaml'
            if (-not (Test-Path -LiteralPath $nightly)) {
                Write-Log "refused: $nightly does not exist (RUNBOOK.md, step 'Nightly')"
                $code = 2
                break
            }
            $code = Invoke-Logged $agentExe @('nightly', '--config', $nightly) $py
            if ($code -eq 0) {
                $code = Invoke-Logged $agentExe @('confirmations', 'auto-record') $py
            }
        }
        'backup' {
            $info = Get-InstallInfo $InstallRoot
            $migrate = Read-EnvFile (Join-Path $config 'migrate.env')
            $dir = Join-Path $InstallRoot 'backups'
            Assert-NoReparsePoint $dir $InstallRoot
            $file = Join-Path $dir ('{0}-{1:yyyyMMdd-HHmmss}.dump' -f $info.DbName, (Get-Date))
            $pgEnv = @{ PGPASSWORD = $migrate['DB_OWNER_PASSWORD'] }
            $code = Invoke-Logged (Join-Path $info.PgBin 'pg_dump.exe') @('--host', $info.PgHost, '--port', [string]$info.PgPort, '--username', $info.DbOwner, '--format', 'custom', '--file', $file, $info.DbName) $pgEnv
            if ($code -eq 0) {
                # a dump that pg_restore cannot list is no backup
                $code = Invoke-Logged (Join-Path $info.PgBin 'pg_restore.exe') @('--list', $file) @{}
            }
            if ($code -eq 0) {
                $cut = (Get-Date).AddDays(-$KeepDays)
                foreach ($f in @(Get-FilesNoReparse $dir @('*.dump') | Where-Object { $_.LastWriteTime -lt $cut })) {
                    Remove-FileUnder $f $dir; Write-Log ('removed old backup ' + $f.Name)
                }
                # the backup's own old logs (system-logs\ is closed to the service account)
                foreach ($f in @(Get-FilesNoReparse $logDir @('*.log') | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-30) })) {
                    Remove-FileUnder $f $logDir
                }
            } else {
                Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
            }
        }
        'cleanup' {
            $logs = Join-Path $InstallRoot 'logs'
            Assert-NoReparsePoint $logs $InstallRoot
            $cut = (Get-Date).AddDays(-$KeepDays)
            $old = @(Get-FilesNoReparse $logs @('*.log', '*.log.old') | Where-Object { $_.LastWriteTime -lt $cut -and $_.FullName -ne $log })
            foreach ($f in $old) { Remove-FileUnder $f $logs }
            Write-Log ('removed {0} log files older than {1} days' -f @($old).Count, $KeepDays)
        }
    }
} catch {
    Write-Log ('failed: ' + $_.Exception.GetType().Name + ': ' + $_.Exception.Message)
    $code = 1
}
exit $code
