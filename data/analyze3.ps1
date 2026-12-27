param([int]$TimeoutSec = 10)

$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

$probe = Get-Content .\childprobe.json -Raw -Encoding UTF8 | ConvertFrom-Json
$singles = $probe | Where-Object kind -eq 'SINGLE'

$rows = $singles | ForEach-Object -Parallel {
  $o = [ordered]@{ url = $_.url; pairs = @(); err = '' }
  try {
    $r = Invoke-WebRequest -Uri $_.url -TimeoutSec $using:TimeoutSec -UseBasicParsing -Headers @{ 'User-Agent' = 'okhttp/3.15' } -MaximumRedirection 5
    $raw = $r.Content; if ($raw -is [byte[]]) { $raw = [Text.Encoding]::UTF8.GetString($raw) }
    $j = ([string]$raw) | ConvertFrom-Json -ErrorAction Stop
    $list = New-Object System.Collections.Generic.List[object]
    foreach ($s in @($j.sites)) {
      $list.Add([pscustomobject]@{ sig = "$([string]$s.api)|$([string]$s.ext)"; name = [string]$s.name; api = [string]$s.api })
    }
    $o.pairs = $list
  } catch { $o.err = 'x' }
  [pscustomobject]$o
} -ThrottleLimit 12

$map = @{}
foreach ($r in $rows) { foreach ($p in $r.pairs) { if ($p.sig -ne '|' -and -not $map.ContainsKey($p.sig)) { $map[$p.sig] = $p } } }
$uniq = $map.Values

$buckets = [ordered]@{
  '网盘/分享盘'   = '网盘|云盘|夸克|阿里|115|UC|PikPak|迅雷|分享|TG|盘'
  '磁力/BT'       = '磁力|BT|种子|P2P|影搜'
  '短剧'           = '短剧'
  '动漫/番剧'      = '动漫|番剧|动漫|动画|国漫|日漫'
  '音乐/KTV/有声'  = '音乐|KTV|有声|听书|电台|MV|音乐台'
  '教育/课堂'      = '课堂|小学|初中|高中|儿童|启蒙|少儿|教育|考研|英语'
  '豆瓣/榜单'      = '豆瓣|榜单|推荐|热播'
  '弹幕/秒播'      = '弹幕|秒播|闪电'
  '4K/HDR/蓝光'    = '4K|HDR|蓝光|原盘|高清|杜比'
  '直播/电视'      = '直播|电视|IPTV|央视|卫视'
  '解析/工具'      = '解析|配置|工具|检测|推送'
}
$res = foreach ($k in $buckets.Keys) {
  $pat = $buckets[$k]
  $n = @($uniq | Where-Object { $_.name -match $pat }).Count
  [pscustomobject]@{ bucket = $k; n = $n }
}
$hit = ($res | Measure-Object n -Sum).Sum
$res | ForEach-Object { "{0,4}  {1}" -f $_.n, $_.bucket }
"uniq=$($uniq.Count)  hit=$hit  未归类(纯影视等)=$($uniq.Count - ($uniq | Where-Object { $p=$_.name; ($buckets.Values | Where-Object { $p -match $_ }) -ne $null }).Count)"
$res | ConvertTo-Json | Set-Content -LiteralPath .\stats3.json -Encoding UTF8
