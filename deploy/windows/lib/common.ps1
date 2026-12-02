# Shared helpers of install.ps1, update.ps1, uninstall.ps1 and jobs\run-job.ps1 (dot-sourced).
# Windows PowerShell 5.1 compatible: no ternary, no `??`, no PowerShell 7 only cmdlets.
# Secrets never reach the console, a log or a command line: they go into files with ACLs, or into
# the environment of the one child process that needs them.

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# WinSW: pinned release and the SHA256 of its WinSW-x64.exe (computed on download, 30 Nov 2026;
# the file size matches GitHub's release page, 18,243,033 bytes). Newer 2.13+ builds appeared in
# Nov 2026 after three quiet years: stay on 2.12.0 until they have a track record.
$script:WinSWVersion = 'v2.12.0'
$script:WinSWUrl = 'https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe'
$script:WinSWSha256 = '05B82D46AD331CC16BDC00DE5C6332C1EF818DF8CEEFCD49C726553209B3A0DA'

$script:Services = @('innova-api', 'innova-web', 'innova-listener')
$script:Tasks = @('innova-erp-export', 'innova-nightly', 'innova-db-backup', 'innova-log-cleanup')
$script:TaskFolder = '\Innova\'

function Write-Step([string]$Message) {
    Write-Host ("==> " + $Message) -ForegroundColor Cyan
}

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this script in an elevated PowerShell (Run as administrator).'
    }
}

function New-RandomBytes([int]$Count) {
    $bytes = New-Object byte[] $Count
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ,$bytes
}

function New-HexSecret([int]$Bytes = 32) {
    return (-join ((New-RandomBytes $Bytes) | ForEach-Object { $_.ToString('x2') }))
}

function New-Base64Secret([int]$Bytes = 32) {
    return [Convert]::ToBase64String((New-RandomBytes $Bytes))
}

# A Fernet key = URL-safe base64 of 32 random bytes, padding kept (cryptography.fernet).
function New-FernetKey {
    return [Convert]::ToBase64String((New-RandomBytes 32)).Replace('+', '-').Replace('/', '_')
}

# UTF-8 without a BOM and with LF line ends: what python-dotenv and node --env-file expect.
function Write-Utf8File([string]$Path, [string]$Text) {
    $enc = New-Object Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($Path, $Text.Replace("`r`n", "`n"), $enc)
}

function Read-EnvFile([string]$Path) {
    $values = @{}
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#')) { continue }
        $i = $t.IndexOf('=')
        if ($i -lt 1) { continue }
        $values[$t.Substring(0, $i).Trim()] = $t.Substring($i + 1).Trim()
    }
    return $values
}

# ---- link-following guards ----------------------------------------------------------------------------
# The service account can modify logs\ and the data folder. A junction or symlink it plants there
# must never steer a write or delete by an administrator or SYSTEM elsewhere. So privileged code
# (a) writes only into folders the service account cannot modify (system-logs\, backups\, config\),
# (b) refuses a path when it or any parent up to the install root is a reparse point, and
# (c) enumerates without entering reparse points and re-checks each file before deleting it.

function Test-ReparsePoint([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    return $null -ne $item -and [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint)
}

# Throws when $Path or any existing parent up to and including $Root is a junction or symlink.
function Assert-NoReparsePoint([string]$Path, [string]$Root) {
    $rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $p = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if (-not ($p -ieq $rootFull -or $p.StartsWith($rootFull + '\', [StringComparison]::OrdinalIgnoreCase))) {
        throw "refused: $Path is outside $Root"
    }
    while ($true) {
        if (Test-ReparsePoint $p) { throw "refused: $p is a junction or symbolic link" }
        if ($p -ieq $rootFull) { break }
        $p = Split-Path -Parent $p
        if (-not $p) { break }
    }
}

# Files under $Dir matching $Patterns, never entering a reparse point (manual recursion).
function Get-FilesNoReparse([string]$Dir, [string[]]$Patterns) {
    $found = @()
    foreach ($item in @(Get-ChildItem -LiteralPath $Dir -Force -Attributes '!ReparsePoint' -ErrorAction Stop)) {
        if ($item.PSIsContainer) {
            $found += Get-FilesNoReparse $item.FullName $Patterns
        } else {
            foreach ($pat in $Patterns) { if ($item.Name -like $pat) { $found += $item; break } }
        }
    }
    return $found
}

# Deletes one file only if it is still a plain file under $Root, reached through no reparse point.
function Remove-FileUnder([IO.FileInfo]$File, [string]$Root) {
    Assert-NoReparsePoint $File.FullName $Root
    Remove-Item -LiteralPath $File.FullName -Force
}

function Test-Command([string]$Name) {
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

# Runs a native program; a non-zero exit code throws. $Env holds variables for this child only.
# Stderr is not turned into PowerShell errors (Windows PowerShell 5.1 would stop on any line).
function Invoke-Native {
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$WorkingDirectory = (Get-Location).Path,
        [hashtable]$Env = @{},
        [string]$InputText = $null
    )
    $saved = @{}
    foreach ($k in $Env.Keys) {
        $saved[$k] = [Environment]::GetEnvironmentVariable($k, 'Process')
        [Environment]::SetEnvironmentVariable($k, [string]$Env[$k], 'Process')
    }
    $oldPref = $ErrorActionPreference
    Push-Location $WorkingDirectory
    try {
        $ErrorActionPreference = 'Continue'
        if ($null -ne $InputText) {
            $InputText | & $FilePath @Arguments
        } else {
            & $FilePath @Arguments
        }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldPref
        Pop-Location
        foreach ($k in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($k, $saved[$k], 'Process')
        }
    }
    if ($code -ne 0) {
        throw ("'{0} {1}' failed with exit code {2}" -f (Split-Path $FilePath -Leaf), ($Arguments -join ' '), $code)
    }
}

# Replaces the ACL of $Path: inheritance off; Administrators and SYSTEM full control; $Modify and
# $Read identities as given (folders: inherited by files and subfolders).
function Set-RestrictedAcl {
    param(
        [Parameter(Mandatory)][string]$Path,
        [string[]]$Modify = @(),
        [string[]]$Read = @()
    )
    $isDir = (Get-Item -LiteralPath $Path).PSIsContainer
    if ($isDir) {
        $acl = New-Object Security.AccessControl.DirectorySecurity
        $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    } else {
        $acl = New-Object Security.AccessControl.FileSecurity
        $inherit = [Security.AccessControl.InheritanceFlags]::None
    }
    $acl.SetAccessRuleProtection($true, $false)
    $none = [Security.AccessControl.PropagationFlags]::None
    $allow = [Security.AccessControl.AccessControlType]::Allow
    $grants = @(
        @('BUILTIN\Administrators', 'FullControl'),
        @('NT AUTHORITY\SYSTEM', 'FullControl')
    )
    foreach ($m in $Modify) { $grants += , @($m, 'Modify') }
    foreach ($r in $Read) { $grants += , @($r, 'ReadAndExecute') }
    foreach ($g in $grants) {
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($g[0], $g[1], $inherit, $none, $allow)
        $acl.AddAccessRule($rule)
    }
    $acl.SetOwner((New-Object Security.Principal.NTAccount('BUILTIN\Administrators')))
    Set-Acl -LiteralPath $Path -AclObject $acl
}

# LSA user rights (Log on as a service / as a batch job, deny interactive logon) without secedit.
function Grant-UserRight([string]$Account, [string]$Right) {
    if (-not ('Innova.Lsa' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Security.Principal;
namespace Innova {
  public static class Lsa {
    [StructLayout(LayoutKind.Sequential)] struct UNICODE_STRING { public ushort Length; public ushort MaximumLength; public IntPtr Buffer; }
    [StructLayout(LayoutKind.Sequential)] struct OBJECT_ATTRIBUTES { public int Length; public IntPtr RootDirectory; public IntPtr ObjectName; public uint Attributes; public IntPtr SecurityDescriptor; public IntPtr SecurityQualityOfService; }
    [DllImport("advapi32.dll")] static extern uint LsaOpenPolicy(IntPtr SystemName, ref OBJECT_ATTRIBUTES ObjectAttributes, uint DesiredAccess, out IntPtr PolicyHandle);
    [DllImport("advapi32.dll")] static extern uint LsaAddAccountRights(IntPtr PolicyHandle, byte[] AccountSid, UNICODE_STRING[] UserRights, uint CountOfRights);
    [DllImport("advapi32.dll")] static extern uint LsaClose(IntPtr PolicyHandle);
    [DllImport("advapi32.dll")] static extern uint LsaNtStatusToWinError(uint Status);
    public static void AddRight(string account, string right) {
      var sid = (SecurityIdentifier)new NTAccount(account).Translate(typeof(SecurityIdentifier));
      var sidBytes = new byte[sid.BinaryLength]; sid.GetBinaryForm(sidBytes, 0);
      var attrs = new OBJECT_ATTRIBUTES();
      IntPtr policy;
      uint status = LsaOpenPolicy(IntPtr.Zero, ref attrs, 0x00000800 | 0x00000010, out policy);
      if (status != 0) throw new System.ComponentModel.Win32Exception((int)LsaNtStatusToWinError(status));
      try {
        var us = new UNICODE_STRING();
        us.Buffer = Marshal.StringToHGlobalUni(right);
        us.Length = (ushort)(right.Length * 2); us.MaximumLength = (ushort)((right.Length + 1) * 2);
        try {
          status = LsaAddAccountRights(policy, sidBytes, new[] { us }, 1);
          if (status != 0) throw new System.ComponentModel.Win32Exception((int)LsaNtStatusToWinError(status));
        } finally { Marshal.FreeHGlobal(us.Buffer); }
      } finally { LsaClose(policy); }
    }
  }
}
'@
    }
    [Innova.Lsa]::AddRight($Account, $Right)
}

# Downloads (or takes $LocalPath) WinSW and refuses it unless its SHA256 is the pinned one.
function Get-VerifiedWinSW([string]$Destination, [string]$LocalPath = '') {
    if ($LocalPath) {
        Copy-Item -LiteralPath $LocalPath -Destination $Destination -Force
    } elseif (-not (Test-Path -LiteralPath $Destination)) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $script:WinSWUrl -OutFile $Destination -UseBasicParsing
    }
    $hash = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash
    if ($hash -ne $script:WinSWSha256) {
        Remove-Item -LiteralPath $Destination -Force
        throw ("WinSW {0}: SHA256 mismatch (got {1}); file deleted. Download it again from {2}" -f $script:WinSWVersion, $hash, $script:WinSWUrl)
    }
}

function Wait-Http([string]$Url, [int]$TimeoutSec = 120) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $last = ''
    while ((Get-Date) -lt $deadline) {
        try {
            return Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 30 -MaximumRedirection 0
        } catch {
            $resp = $null
            if ($_.Exception.PSObject.Properties['Response']) { $resp = $_.Exception.Response }
            if ($null -ne $resp -and [int]$resp.StatusCode -ge 300 -and [int]$resp.StatusCode -lt 400) {
                return $resp  # a redirect (e.g. to the login page) means the server answered
            }
            $last = $_.Exception.Message
            Start-Sleep -Seconds 3
        }
    }
    throw ("{0} did not answer within {1} s: {2}" -f $Url, $TimeoutSec, $last)
}

function Test-ApiHealth([int]$TimeoutSec = 180) {
    $r = Wait-Http 'http://127.0.0.1:8000/health' $TimeoutSec
    $health = $r.Content | ConvertFrom-Json
    if (-not $health.db.ok) { throw ('API health: database not reachable (' + $health.db.detail + ')') }
    Write-Host ('API health: status ' + $health.status + ', database ok') -ForegroundColor Green
}

# Rewrites <InstallRoot>\services\<id>.xml from the installed release's templates (the same
# replacements as install.ps1). The services stay registered with their logon.
function Update-ServiceXml([string]$InstallRoot, $Info) {
    $templates = Join-Path $InstallRoot 'app\deploy\windows\services'
    $nodeExe = (Get-Command node).Source
    foreach ($id in $script:Services) {
        $xml = Join-Path (Join-Path $InstallRoot 'services') "$id.xml"
        if (-not (Test-Path -LiteralPath $xml)) { continue }  # not installed: install.ps1 adds it
        $text = [IO.File]::ReadAllText((Join-Path $templates "$id.xml"))
        $text = $text.Replace('__INSTALL_ROOT__', $InstallRoot).Replace('__DATA_ROOT__', $Info.DataRoot)
        $text = $text.Replace('__NODE_EXE__', $nodeExe).Replace('__PG_SERVICE__', $Info.PgService)
        Write-Utf8File $xml $text
    }
}

function Get-InstallInfo([string]$InstallRoot) {
    $path = Join-Path $InstallRoot 'config\install.json'
    if (-not (Test-Path -LiteralPath $path)) { throw "$path not found: run install.ps1 first." }
    return Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
}

# Copies a release (a git checkout or an unpacked archive) into $Destination without build output,
# dependencies, git metadata, local data or retired material.
function Copy-Release([string]$Source, [string]$Destination) {
    $src = (Resolve-Path -LiteralPath $Source).Path
    if (-not (Test-Path -LiteralPath (Join-Path $src 'system\agent\pyproject.toml'))) {
        throw "$src does not look like the repository (system\agent\pyproject.toml missing)."
    }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $excludeDirs = @('.git', 'node_modules', '.venv', '.next', 'var', 'archive', 'results', '.claude', 'test-results', 'playwright-report')
    # /MIR never purges the excluded folders, so a re-run keeps .venv and node_modules
    $rcArgs = @($src, $Destination, '/MIR', '/NFL', '/NDL', '/NJH', '/NP', '/R:2', '/W:2', '/XD') + $excludeDirs + @('/XF', '.env', '*.duckdb', '*.parquet', '*.mbox', '*.eml')
    $oldPref = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & robocopy.exe @rcArgs | Out-Null; $code = $LASTEXITCODE } finally { $ErrorActionPreference = $oldPref }
    if ($code -ge 8) { throw "robocopy failed with exit code $code" }
}

function Install-PythonEnv([string]$InstallRoot) {
    $agent = Join-Path $InstallRoot 'app\system\agent'
    $uvEnv = @{
        UV_PYTHON_INSTALL_DIR = (Join-Path $InstallRoot 'tools\python')
        UV_CACHE_DIR          = (Join-Path $InstallRoot 'tools\uv-cache')
        UV_PYTHON_PREFERENCE  = 'only-managed'
        UV_LINK_MODE          = 'copy'
    }
    Invoke-Native -FilePath 'uv' -Arguments @('python', 'install', '3.12') -Env $uvEnv
    Invoke-Native -FilePath 'uv' -Arguments @('sync', '--frozen', '--no-dev', '--extra', 'cloud', '--extra', 'risk', '--python', '3.12') -WorkingDirectory $agent -Env $uvEnv
}

# Postgres as the owner: alembic upgrade head. APP_DB_PASSWORD is deliberately NOT passed: the app
# role and its password are set by install.ps1 as the superuser (the owner has no CREATEROLE).
function Invoke-Migrations([string]$InstallRoot) {
    $agent = Join-Path $InstallRoot 'app\system\agent'
    $migrate = Read-EnvFile (Join-Path $InstallRoot 'config\migrate.env')
    Invoke-Native -FilePath (Join-Path $agent '.venv\Scripts\alembic.exe') -Arguments @('upgrade', 'head') -WorkingDirectory $agent -Env @{ DATABASE_URL = $migrate['DATABASE_URL']; APP_DB_PASSWORD = ''; PYTHONUTF8 = '1' }
}

# system/ui into system/web/public/ui, then the Next standalone server with its static files.
function Build-Web([string]$InstallRoot) {
    $app = Join-Path $InstallRoot 'app'
    $ui = Join-Path $app 'system\ui'
    $web = Join-Path $app 'system\web'
    $buildEnv = @{ NEXT_TELEMETRY_DISABLED = '1'; CI = '1' }
    Invoke-Native -FilePath 'corepack' -Arguments @('pnpm', 'install', '--frozen-lockfile') -WorkingDirectory $ui -Env $buildEnv
    Invoke-Native -FilePath 'corepack' -Arguments @('pnpm', 'build') -WorkingDirectory $ui -Env $buildEnv
    # hoisted node_modules: Next's standalone output copies pnpm's symlinked layout otherwise,
    # which needs symlink rights (admin + Developer Mode) on Windows.
    Invoke-Native -FilePath 'corepack' -Arguments @('pnpm', 'install', '--frozen-lockfile', '--config.node-linker=hoisted') -WorkingDirectory $web -Env $buildEnv
    Invoke-Native -FilePath 'corepack' -Arguments @('pnpm', 'build') -WorkingDirectory $web -Env $buildEnv
    $standalone = Join-Path $web '.next\standalone'
    if (-not (Test-Path -LiteralPath (Join-Path $standalone 'server.js'))) {
        throw "$standalone\server.js missing: the Next build did not produce the standalone server."
    }
    Copy-Item -Recurse -Force -Path (Join-Path $web '.next\static') -Destination (Join-Path $standalone '.next\static')
    Copy-Item -Recurse -Force -Path (Join-Path $web 'public') -Destination (Join-Path $standalone 'public')
}

function Stop-InnovaServices {
    foreach ($s in @('innova-listener', 'innova-web', 'innova-api')) {
        $svc = Get-Service -Name $s -ErrorAction SilentlyContinue
        if ($null -ne $svc -and $svc.Status -ne 'Stopped') {
            Write-Host "stopping $s"
            Stop-Service -Name $s -Force
            $svc.WaitForStatus('Stopped', (New-TimeSpan -Seconds 60))
        }
    }
}

function Start-InnovaServices([switch]$WithListener) {
    $names = @('innova-api', 'innova-web')
    if ($WithListener) { $names += 'innova-listener' }
    foreach ($s in $names) {
        if (Get-Service -Name $s -ErrorAction SilentlyContinue) {
            Write-Host "starting $s"
            Start-Service -Name $s
        }
    }
}

function Set-InnovaTasksEnabled([bool]$Enabled) {
    foreach ($t in @('innova-erp-export', 'innova-nightly')) {
        $task = Get-ScheduledTask -TaskPath $script:TaskFolder -TaskName $t -ErrorAction SilentlyContinue
        if ($null -eq $task) { continue }
        if ($Enabled) { Enable-ScheduledTask -InputObject $task | Out-Null } else { Disable-ScheduledTask -InputObject $task | Out-Null }
    }
}

# Sign in with Google from the OAuth client's downloaded JSON (docs/reference/connections.md §4).
# An update keeps an existing web.env, so the AUTH_GOOGLE_CLIENT_FILE line is appended when the key is
# missing (idempotent); google.json, when present, gets the same ACL as .env (it holds the secret).
function Set-GoogleClientFile([string]$InstallRoot, [string]$SvcUser) {
    $config = Join-Path $InstallRoot 'config'
    $webEnv = Join-Path $config 'web.env'
    $file = Join-Path $config 'google.json'
    if (Test-Path -LiteralPath $webEnv) {
        if (-not (Read-EnvFile $webEnv).ContainsKey('AUTH_GOOGLE_CLIENT_FILE')) {
            $text = [IO.File]::ReadAllText($webEnv).TrimEnd("`r", "`n")
            $text += "`n`n# Sign in with Google: the OAuth client's Download JSON (Web application), then Restart-Service innova-web`n"
            $text += "AUTH_GOOGLE_CLIENT_FILE=$file`n"
            Write-Utf8File $webEnv $text
            Write-Host 'web.env: added AUTH_GOOGLE_CLIENT_FILE'
        }
    }
    if (Test-Path -LiteralPath $file) { Set-RestrictedAcl -Path $file -Read @($SvcUser) }
}

