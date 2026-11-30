<#
.SYNOPSIS
  One scheduled job of Innova Supplier Follow-up (Task Scheduler runs this script; see install.ps1).

.DESCRIPTION
  export   innova-agent connections export --if-due   (every 5 min; the app's schedule decides)
  nightly  innova-agent nightly --config config\nightly.yaml, then confirmations auto-record
           (the confirmations check itself is the nightly's `confirmations` step)
  backup   pg_dump -Fc of the app database into backups\, keeps -KeepDays days (runs as SYSTEM)
  cleanup  deletes logs older than -KeepDays days (runs as SYSTEM)

  Output goes to <InstallRoot>\logs\jobs\<job>-<yyyy-MM-dd>.log (counts and classes only: the app
  never prints data values). The exit code is the job's, so Task Scheduler's "Last Run Result"
  shows a failure.
#>
param(
    [Parameter(Mandatory)][ValidateSet('export', 'nightly', 'backup', 'cleanup')][string]$Job,
    [string]$InstallRoot = 'D:\innova',
    [int]$KeepDays = 14
)

. (Join-Path $PSScriptRoot '..\lib\common.ps1')

$config = Join-Path $InstallRoot 'config'
$agentExe = Join-Path $InstallRoot 'app\system\agent\.venv\Scripts\innova-agent.exe'
$logDir = Join-Path $InstallRoot 'logs\jobs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ('{0}-{1:yyyy-MM-dd}.log' -f $Job, (Get-Date))

function Write-Log([string]$Text) {
    Add-Content -LiteralPath $log -Value ('{0:yyyy-MM-dd HH:mm:ss} [{1}] {2}' -f (Get-Date), $Job, $Text) -Encoding UTF8
}

# Runs one program with the config folder as working directory (pydantic reads .env from there),
# appends its stdout and stderr to the day's log and returns its exit code.
function Invoke-Logged([string]$FilePath, [string[]]$Arguments, [hashtable]$Env = @{}) {
    $out = [IO.Path]::GetTempFileName()
    $err = [IO.Path]::GetTempFileName()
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
            $file = Join-Path $dir ('{0}-{1:yyyyMMdd-HHmmss}.dump' -f $info.DbName, (Get-Date))
            $pgEnv = @{ PGPASSWORD = $migrate['DB_OWNER_PASSWORD'] }
            $code = Invoke-Logged (Join-Path $info.PgBin 'pg_dump.exe') @('--host', $info.PgHost, '--port', [string]$info.PgPort, '--username', $info.DbOwner, '--format', 'custom', '--file', $file, $info.DbName) $pgEnv
            if ($code -eq 0) {
                # a dump that pg_restore cannot list is no backup
                $code = Invoke-Logged (Join-Path $info.PgBin 'pg_restore.exe') @('--list', $file) @{}
            }
            if ($code -eq 0) {
                $old = Get-ChildItem -LiteralPath $dir -Filter '*.dump' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) }
                foreach ($f in $old) { Remove-Item -LiteralPath $f.FullName -Force; Write-Log ('removed old backup ' + $f.Name) }
            } else {
                Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
            }
        }
        'cleanup' {
            $old = Get-ChildItem -Path (Join-Path $InstallRoot 'logs\*') -Recurse -File -Include '*.log', '*.log.old' |
                Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) -and $_.FullName -ne $log }
            foreach ($f in $old) { Remove-Item -LiteralPath $f.FullName -Force }
            Write-Log ('removed {0} log files older than {1} days' -f @($old).Count, $KeepDays)
        }
    }
} catch {
    Write-Log ('failed: ' + $_.Exception.GetType().Name + ': ' + $_.Exception.Message)
    $code = 1
}
exit $code
