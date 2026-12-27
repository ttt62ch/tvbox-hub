# adb_verify.ps1 - 安卓端 TVBox / 影视仓 / OK影视 数据源"真机"验证脚本
# 用法：
#   .\tools\adb_verify.ps1 -Ip 192.168.1.50:5555
#   .\tools\adb_verify.ps1 -Ip 192.168.1.50:5555 -Apk ".\播放器\影视仓 6.2.8-电视版-64位.apk"
#   .\tools\adb_verify.ps1 -Ip 192.168.1.50:5555 -PullPrefs -Pkg com.fongmi.android.tv
# 说明：电视盒子必须先开"网络调试/ADB 调试"，端口常见 5555。
param(
  [Parameter(Mandatory=$true)][string]$Ip,
  [string]$Apk = "",
  [string]$Pkg = "",
  [switch]$PullPrefs,
  [string]$OutDir = ".\data\device"
)
$ErrorActionPreference = 'Stop'

# 1. 找 adb：优先 SDK platform-tools，其次"开心电视助手"
$cands = @(
  "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe",
  "D:\迅雷云盘\开心电视助手8.2版本By剑心\Release\adb.exe"
)
$adb = $cands | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $adb) { throw "未找到 adb.exe，请安装 SDK platform-tools 或指定路径" }
Write-Host "adb = $adb"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function A { param([string[]]$a) & $adb @a }

# 2. 连接
Write-Host "`n== 连接 $Ip ==" -ForegroundColor Cyan
A @("connect", $Ip)
Start-Sleep -Milliseconds 800
A @("devices", "-l")

# 3. 设备信息（ABI 决定 APK 能不能装）
Write-Host "`n== 设备信息 ==" -ForegroundColor Cyan
$props = @{
  model = (A @("shell","getprop","ro.product.model"))   -join ''
  abi   = (A @("shell","getprop","ro.product.cpu.abilist")) -join ''
  sdk   = (A @("shell","getprop","ro.build.version.sdk")) -join ''
  root  = (A @("shell","id")) -join ''
}
$props.GetEnumerator() | ForEach-Object { "{0,-6} {1}" -f $_.Key, $_.Value }

# 4. 装包
if ($Apk) {
  if (-not (Test-Path $Apk)) { throw "APK 不存在: $Apk" }
  Write-Host "`n== 安装 $([IO.Path]::GetFileName($Apk)) ==" -ForegroundColor Cyan
  A @("install","-r","-g",(Resolve-Path $Apk).Path)
  Write-Host "提示：若报 INSTALL_FAILED_NO_MATCHING_ABIS，说明该 APK 的 so 架构与盒子不符（本项目 13 个 APK 全是 arm，x86 模拟器装不上）"
}

# 5. 已装 TVBox 系应用的包名
Write-Host "`n== 设备上的 TVBox 系应用 ==" -ForegroundColor Cyan
$pkgs = A @("shell","pm","list","packages")
$pkgs | Select-String -Pattern 'tvbox|fongmi|ysc|影视|catvod|ok' -CaseSensitive:$false

# 6. 启动 + 抓日志
if ($Pkg) {
  Write-Host "`n== 启动 $Pkg 并抓 logcat ==" -ForegroundColor Cyan
  A @("shell","am","start","-n","$Pkg/.ui.activity.HomeActivity") 2>$null | Out-Null
  A @("logcat","-c")
  Start-Sleep -Seconds 2
  A @("shell","am","start","-n","$Pkg/.ui.activity.HomeActivity") 2>$null | Out-Null
  Write-Host "请在电视上用遥控器进入【设置 → 接口/数据源】粘贴你的多仓地址，20 秒后自动抓日志..." -ForegroundColor Yellow
  Start-Sleep -Seconds 20
  $log = Join-Path $OutDir ("logcat_" + ($Pkg -replace '[^\w]','_') + "_" + (Get-Date -Format 'yyyyMMdd_HHmmss') + ".txt")
  A @("logcat","-d","-v","time") | Out-File -FilePath $log -Encoding utf8
  Write-Host "日志 -> $log"
  Write-Host "关键行（解析失败/跳过/引擎加载）："
  Select-String -Path $log -Pattern 'echo|skip|incomplete|spider|jar|json|Exception' -CaseSensitive:$false |
    Select-Object -First 40 | ForEach-Object { "  " + $_.Line.Trim() }
  # 截图留证
  $shot = Join-Path $OutDir ("shot_" + (Get-Date -Format 'HHmmss') + ".png")
  & $adb exec-out screencap -p > $shot
  Write-Host "截图 -> $shot"
}

# 7. 拉取应用配置（需 root；影视仓配置在 Hawk/SharedPreferences，FongMi 在 shared_prefs）
if ($PullPrefs) {
  if (-not $Pkg) { throw "-PullPrefs 需要同时给 -Pkg" }
  Write-Host "`n== 拉取 $Pkg 的配置与缓存 ==" -ForegroundColor Cyan
  $dump = Join-Path $OutDir ("data_" + ($Pkg -replace '[^\w]','_'))
  New-Item -ItemType Directory -Force -Path $dump | Out-Null
  & $adb shell "su -c 'cp -r /data/data/$Pkg/shared_prefs /sdcard/_prefs'" 2>$null | Out-Null
  & $adb shell "su -c 'cp -r /data/data/$Pkg/files /sdcard/_files'"      2>$null | Out-Null
  & $adb pull /sdcard/_prefs "$dump\shared_prefs" 2>$null | Out-Null
  & $adb pull /sdcard/_files "$dump\files"        2>$null | Out-Null
  & $adb shell "rm -rf /sdcard/_prefs /sdcard/_files" 2>$null | Out-Null
  Write-Host "配置 -> $dump"
  Write-Host "提示：无 root 时改用  run-as $Pkg  （仅 debug 包可用）"
}

Write-Host "`n== 完成 ==" -ForegroundColor Green
