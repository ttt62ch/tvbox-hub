# run_weekly.ps1 -- 每周自动复检并更新数据库（全流水线：采集→探活→载体验证→修复→归档→导出）
# 用法: powershell -ExecutionPolicy Bypass -File .\scripts\run_weekly.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir ('weekly-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

function Log($msg) {
    ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg) |
        Out-File -FilePath $log -Append -Encoding utf8
}

Log 'weekly pipeline start'
$py = if (Get-Command py -ErrorAction SilentlyContinue) { 'py' } else { 'python' }
$argList = @()
if ($py -eq 'py') { $argList += '-3' }
$argList += @('-m', 'tvboxhub', '--auto', '--no-browser')
& $py @argList 2>&1 | ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
$code = $LASTEXITCODE
Log ("weekly pipeline end, exit=" + $code)
exit $code
