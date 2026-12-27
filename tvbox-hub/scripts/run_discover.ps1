# TVBox-Hub 月度入口发现：每月 1 日 09:30 跑一次
# 只做"发现入口 -> 并清单 -> 采集入库 -> 探活/补抽"，导出与死链修复交给每日任务
$ErrorActionPreference = 'Continue'
$env:PYTHONIOENCODING = 'utf-8'
$prj = 'D:\PPT\TV点播软件'
$root = Join-Path $prj 'tvbox-hub'
$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir ('discover-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

function Say($msg) {
    $line = '[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg
    $line | Out-File -FilePath $log -Append -Encoding utf8
}

Say '月度发现开始'
Set-Location -LiteralPath $prj

& py -3 'tools\discover_entries.py' --hosts github,gitlab,codeberg --repos 12 --per-repo 2 --merge 2>&1 |
    ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
Say ("discover_entries 退出码 " + $LASTEXITCODE)

Set-Location -LiteralPath $root
& py -3 -c "from tvboxhub import core,engine;t=engine.Task('ingest');print(core.ingest(t))" 2>&1 |
    ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
Say ("ingest 退出码 " + $LASTEXITCODE)

Set-Location -LiteralPath $prj
& py -3 'tools\probe_coverage.py' 2>&1 | ForEach-Object { "$_" } | Out-File -FilePath $log -Append -Encoding utf8
Say ("probe_coverage 退出码 " + $LASTEXITCODE)

Say '月度发现结束'
exit 0