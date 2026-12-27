# run_weekly.ps1 -- 本地为主：每周自动复检、更新数据库、镜像 jar、校验并发布 gh-pages
# 用法: powershell -ExecutionPolicy Bypass -File .\scripts\run_weekly.ps1
param(
  [int]$AssetLimit = 20
)
$ErrorActionPreference = 'Continue'
# PowerShell 5.1 管道默认按 GBK 解码，设为 UTF-8 避免日志中文乱码
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$hub = (Split-Path -Parent $PSScriptRoot).Trim()
$proj = Split-Path -Parent $hub
Set-Location -LiteralPath $hub
$env:PYTHONPATH = $hub
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:GIT_TERMINAL_PROMPT = '0'
$env:TVBOX_AUTO_FORCE = '1'
if (-not $env:TVBOX_PUBLIC_BASE) { $env:TVBOX_PUBLIC_BASE = 'https://ttt62ch.github.io/tvbox-hub/' }
$logDir = Join-Path $hub 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir ('weekly-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

# 日志轮转：单日日志超过 10MB 轮转为 .old（只保留 1 份）；清理 30 天前日志
$maxLogBytes = 10MB
if ((Test-Path -LiteralPath $log) -and ((Get-Item -LiteralPath $log).Length -gt $maxLogBytes)) {
    $old = $log + '.old'
    if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Force }
    Move-Item -LiteralPath $log -Destination $old -Force
}
$cutoff = (Get-Date).AddDays(-30)
Get-ChildItem -LiteralPath $logDir -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'weekly-*.log*' -and $_.LastWriteTime -lt $cutoff } |
    Remove-Item -Force -ErrorAction SilentlyContinue

function Log($msg) {
    ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg) |
        Out-File -FilePath $log -Append -Encoding utf8
}

$py = 'python'

Log ("weekly pipeline start, hub=" + $hub + ", cwd=" + (Get-Location).Path)

# 1) 统一流水线（先更新数据库与站点，确保本周新发现的 jar 也能当周镜像）
& $py -m tvboxhub --auto --no-browser 2>&1 | ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
$code = $LASTEXITCODE
Log ("weekly pipeline end, exit=" + $code)
if ($code -ne 0) { exit $code }

# 2) 增量镜像 jar 到 Pages 资产目录（失败不阻断主流程）
if ($AssetLimit -gt 0) {
    Log ("asset mirror start, limit=" + $AssetLimit)
    try {
        & $py (Join-Path $proj 'tools\asset_mirror.py') `
            --limit $AssetLimit --apply --refresh-days 30 `
            --out (Join-Path $hub 'dist\mine\assets') `
            --base ($env:TVBOX_PUBLIC_BASE.TrimEnd('/') + '/assets') `
            --manifest (Join-Path $proj 'data\assets.json') 2>&1 |
            ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
        Log ("asset mirror end, exit=" + $LASTEXITCODE)
    } catch {
        Log ("asset mirror error: " + $_.Exception.Message)
    }
    # 2b) 镜像后重新导出，让新镜像地址写入 spider
    & $py -m tvboxhub --run export 2>&1 | ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
    $ecode = $LASTEXITCODE
    Log ("re-export end, exit=" + $ecode)
    if ($ecode -ne 0) { exit $ecode }
}

# 3) 校验交付物
& $py -m tvboxhub.validate --dir dist/mine --base $env:TVBOX_PUBLIC_BASE 2>&1 |
    ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
$vcode = $LASTEXITCODE
Log ("validate end, exit=" + $vcode)
if ($vcode -ne 0) { exit $vcode }

# 4) 发布 dist/mine 到 gh-pages（GitHub Pages 只做静态托管）
try {
    & $py (Join-Path $proj 'tools\publish_pages.py') --dist (Join-Path $hub 'dist\mine') --branch gh-pages --base $env:TVBOX_PUBLIC_BASE 2>&1 |
        ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
    $pcode = $LASTEXITCODE
    Log ("publish pages end, exit=" + $pcode)
    if ($pcode -ne 0) { exit $pcode }
} catch {
    Log ("publish pages error: " + $_.Exception.Message)
    exit 1
}

# 5) 可选 L4 真机抽查（需设置 TVBOX_L4_SPOTCHECK=1，并可设 TVBOX_ADB_IP=机顶盒IP:5555；失败不阻断）
if ($env:TVBOX_L4_SPOTCHECK -eq '1') {
    Log ("l4 spotcheck start, ip=" + $env:TVBOX_ADB_IP)
    try {
        & $py (Join-Path $proj 'tools\adb_spotcheck.py') --ip $env:TVBOX_ADB_IP --limit 3 2>&1 |
            ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
        Log ("l4 spotcheck end, exit=" + $LASTEXITCODE)
    } catch {
        Log ("l4 spotcheck error: " + $_.Exception.Message)
    }
}
exit 0
