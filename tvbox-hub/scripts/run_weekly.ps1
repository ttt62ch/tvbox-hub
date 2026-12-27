# run_weekly.ps1 -- 本地为主：每周自动复检、更新数据库、镜像 jar、校验并发布 gh-pages
# 用法: powershell -ExecutionPolicy Bypass -File .\scripts\run_weekly.ps1
param(
  [int]$AssetLimit = 5
)
$ErrorActionPreference = 'Stop'
$hub = Split-Path -Parent $PSScriptRoot
$proj = Split-Path -Parent $hub
Set-Location -LiteralPath $hub
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:GIT_TERMINAL_PROMPT = '0'
if (-not $env:TVBOX_PUBLIC_BASE) { $env:TVBOX_PUBLIC_BASE = 'https://ttt62ch.github.io/tvbox-hub/' }
$logDir = Join-Path $hub 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir ('weekly-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

function Log($msg) {
    ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg) |
        Out-File -FilePath $log -Append -Encoding utf8
}

$py = if (Get-Command py -ErrorAction SilentlyContinue) { 'py' } else { 'python' }
$pyArgs = @()
if ($py -eq 'py') { $pyArgs += '-3' }

Log 'weekly pipeline start'

# 1) 增量镜像 jar 到 Pages 资产目录（失败不阻断主流程）
if ($AssetLimit -gt 0) {
    Log ("asset mirror start, limit=" + $AssetLimit)
    try {
        & $py @pyArgs (Join-Path $proj 'tools\asset_mirror.py') `
            --limit $AssetLimit --apply --skip-existing `
            --out (Join-Path $hub 'dist\mine\assets') `
            --base ($env:TVBOX_PUBLIC_BASE.TrimEnd('/') + '/assets') `
            --manifest (Join-Path $proj 'data\assets.json') 2>&1 |
            ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
        Log ("asset mirror end, exit=" + $LASTEXITCODE)
    } catch {
        Log ("asset mirror error: " + $_.Exception.Message)
    }
}

# 2) 统一流水线
$argList = $pyArgs + @('-m', 'tvboxhub', '--auto', '--no-browser')
& $py @argList 2>&1 | ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
$code = $LASTEXITCODE
Log ("weekly pipeline end, exit=" + $code)
if ($code -ne 0) { exit $code }

# 3) 校验交付物
& $py @pyArgs -m tvboxhub.validate --dir dist/mine --base $env:TVBOX_PUBLIC_BASE 2>&1 |
    ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
$vcode = $LASTEXITCODE
Log ("validate end, exit=" + $vcode)
if ($vcode -ne 0) { exit $vcode }

# 4) 发布 dist/mine 到 gh-pages（GitHub Pages 只做静态托管）
try {
    & $py @pyArgs (Join-Path $proj 'tools\publish_pages.py') --dist (Join-Path $hub 'dist\mine') --branch gh-pages 2>&1 |
        ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
    $pcode = $LASTEXITCODE
    Log ("publish pages end, exit=" + $pcode)
    exit $pcode
} catch {
    Log ("publish pages error: " + $_.Exception.Message)
    exit 1
}
