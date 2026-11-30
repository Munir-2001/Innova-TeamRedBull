<#
.SYNOPSIS
  Removes the Innova Supplier Follow-up services, tasks, IIS site and program files.

.DESCRIPTION
  Keeps: the data folder, the backups, config\ (secrets: without CONNECTIONS_KEY the saved
  connection secrets cannot be read again), the logs and the Postgres database.
  Removes: the WinSW services, the \Innova\ scheduled tasks, the IIS site and app pool, app\,
  app.prev\, tools\, services\ and iis\. -RemoveServiceAccount also deletes the local account.
  The Postgres database is never dropped here (RUNBOOK.md says how, if ever wanted).
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$InstallRoot = 'D:\innova',
    [switch]$RemoveServiceAccount
)

. (Join-Path $PSScriptRoot 'lib\common.ps1')
Assert-Admin
$info = Get-InstallInfo $InstallRoot

Write-Step 'Stopping and removing services'
Stop-InnovaServices
foreach ($id in $script:Services) {
    $exe = Join-Path $InstallRoot "services\$id.exe"
    if ((Get-Service -Name $id -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath $exe)) {
        if ($PSCmdlet.ShouldProcess($id, 'uninstall service')) { Invoke-Native -FilePath $exe -Arguments @('uninstall') }
    }
}

Write-Step 'Removing scheduled tasks'
foreach ($t in $script:Tasks) {
    if (Get-ScheduledTask -TaskPath $script:TaskFolder -TaskName $t -ErrorAction SilentlyContinue) {
        if ($PSCmdlet.ShouldProcess($t, 'unregister task')) { Unregister-ScheduledTask -TaskPath $script:TaskFolder -TaskName $t -Confirm:$false }
    }
}

if (Get-Service -Name 'W3SVC' -ErrorAction SilentlyContinue) {
    Write-Step 'Removing the IIS site and app pool'
    Import-Module WebAdministration
    if (Get-Website -Name 'innova') {
        $ssl = 'IIS:\SslBindings\!443!' + $info.HostName
        if ($PSCmdlet.ShouldProcess('innova', 'remove IIS site')) {
            if (Test-Path $ssl) { Remove-Item $ssl }
            Remove-Website -Name 'innova'
        }
    }
    if ((Test-Path 'IIS:\AppPools\innova') -and $PSCmdlet.ShouldProcess('innova', 'remove app pool')) { Remove-WebAppPool -Name 'innova' }
}

Write-Step 'Removing program files (data, backups, config and logs are kept)'
foreach ($d in @('app', 'app.prev', 'tools', 'services', 'iis')) {
    $p = Join-Path $InstallRoot $d
    if ((Test-Path -LiteralPath $p) -and $PSCmdlet.ShouldProcess($p, 'delete folder')) { Remove-Item -LiteralPath $p -Recurse -Force }
}

if ($RemoveServiceAccount -and (Get-LocalUser -Name $info.ServiceAccount -ErrorAction SilentlyContinue)) {
    if ($PSCmdlet.ShouldProcess($info.ServiceAccount, 'remove local user')) { Remove-LocalUser -Name $info.ServiceAccount }
}
Write-Host ('Kept: ' + $info.DataRoot + ', ' + (Join-Path $InstallRoot 'backups') + ', ' + (Join-Path $InstallRoot 'config') + ', the database ' + $info.DbName) -ForegroundColor Green
