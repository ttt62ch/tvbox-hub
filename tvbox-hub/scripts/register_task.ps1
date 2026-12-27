# register_task.ps1 -- register a daily Windows scheduled task (no admin needed)
# usage: powershell -ExecutionPolicy Bypass -File .\scripts\register_task.ps1 -Time 12:10
param(
  [string]$Time = "12:10",
  [string]$TaskName = "TVBox-Hub-Daily"
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$ps1 = Join-Path $root 'scripts\run_daily.ps1'
if (-not (Test-Path $ps1)) { throw "run_daily.ps1 not found: $ps1" }
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ('-ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $ps1) -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $set -Force | Out-Null
Write-Host "registered: $TaskName  daily at $Time"
Write-Host "check : Get-ScheduledTask -TaskName '$TaskName'"
Write-Host "run   : Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "delete: Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"