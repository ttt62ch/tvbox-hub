# TVBox 数据源每日复检（计划任务入口）
# 用法: pwsh -NoProfile -File D:\PPT\TV点播软件\tools\daily.ps1
$ErrorActionPreference = 'Continue'
$root = 'D:\PPT\TV点播软件'
Set-Location -LiteralPath $root

$logDir = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ((Get-Date -Format 'yyyyMMdd') + '.log')

function Log($msg) {
    $line = '[{0}] {1}' -f (Get-Date -Format 'HH:mm:ss'), $msg
    Write-Host $line
    Add-Content -LiteralPath $log -Value $line -Encoding UTF8
}

$t0 = Get-Date
Log '========== daily recheck start =========='

Log '-- 第1档：子仓（配置层）'
& python .\tools\tvbox.py recheck --target child --timeout 8 --conc 24 *>&1 | Tee-Object -FilePath $log -Append

Log '-- 第2档：苹果CMS 采集接口（内容层）'
& python .\tools\tvbox.py recheck --target site --engine cms --timeout 6 --conc 32 *>&1 | Tee-Object -FilePath $log -Append

Log '-- 第3档：uz 视频源插件（资产层）'
& python .\tools\tvbox.py recheck --target site --video-only --timeout 10 --conc 24 *>&1 | Tee-Object -FilePath $log -Append

Log '-- 发布自有仓库'
& python .\tools\tvbox.py publish --min-sites 5 *>&1 | Tee-Object -FilePath $log -Append

$sec = [int]((Get-Date) - $t0).TotalSeconds
Log ("========== done in {0}s ==========" -f $sec)
