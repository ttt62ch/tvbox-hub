# register_task.ps1 -- register a daily Windows scheduled task (no admin needed)
# usage: powershell -ExecutionPolicy Bypass -File .\scripts\register_task.ps1 -Time 12:10
param(
  [string]$Time = "12:10",
  [string]$TaskName = "TVBox-Hub-Daily",
  [switch]$Weekly
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if ($Weekly) {
  $ps1 = Join-Path $root 'scripts\run_weekly.ps1'
  if (-not (Test-Path $ps1)) { throw "run_weekly.ps1 not found: $ps1" }
  $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At $Time
} else {
  $ps1 = Join-Path $root 'scripts\run_daily.ps1'
  if (-not (Test-Path $ps1)) { throw "run_daily.ps1 not found: $ps1" }
  $trigger = New-ScheduledTaskTrigger -Daily -At $Time
}
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ('-ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $ps1) -WorkingDirectory $root
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $set -Force | Out-Null
Write-Host ("registered: {0}  {1} at {2}" -f $TaskName, $(if ($Weekly) { 'weekly Monday' } else { 'daily' }), $Time)
Write-Host "check : Get-ScheduledTask -TaskName '$TaskName'"
Write-Host "run   : Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "delete: Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"