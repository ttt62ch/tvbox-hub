# run_weekly.ps1 -- 本地为主：每周自动复检、更新数据库、镜像 jar、校验并发布 gh-pages
# 用法: powershell -ExecutionPolicy Bypass -File .\scripts\run_weekly.ps1
param(
  [int]$AssetLimit = 20
)
$ErrorActionPreference = 'Continue'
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
    exit $pcode
} catch {
    Log ("publish pages error: " + $_.Exception.Message)
    exit 1
}
