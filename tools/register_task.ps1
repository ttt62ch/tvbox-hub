# 注册 Windows 计划任务：每天 12:00 自动复检
# 需要管理员权限的 PowerShell 运行（schtasks 建任务本身不需要，但改系统级任务需要）
# 用法: pwsh -NoProfile -File D:\PPT\TV点播软件\tools\register_task.ps1

$taskName = 'TVBox数据源复检'
$script   = 'D:\PPT\TV点播软件\tools\daily.ps1'
$pwsh     = (Get-Command pwsh).Source

$action  = "`"$pwsh`" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""

# 已存在则先删
schtasks /Query /TN $taskName > $null 2>&1
if ($LASTEXITCODE -eq 0) {
    schtasks /Delete /TN $taskName /F | Out-Null
}

# 每 6 小时一轮（12:00 / 18:00 / 00:00 / 06:00），首轮从 12:00 起
schtasks /Create /TN $taskName /TR $action /SC DAILY /ST 12:00 /RI 360 /DU 24:00 /F

schtasks /Query /TN $taskName /FO LIST | Select-String -Pattern 'TaskName|Next Run|Status|Task To Run|Schedule'

Write-Host ''
Write-Host '手动触发一次:  schtasks /Run /TN "TVBox数据源复检"'
Write-Host '查看结果日志:  D:\PPT\TV点播软件\logs\yyyyMMdd.log'
