param([string]$OutFile = '.\children.json', [string]$OutFile2 = '.\childprobe.json', [int]$TimeoutSec = 8)

$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
$UA = @{ 'User-Agent' = 'okhttp/3.15' }

$parents = @(
  'https://cdn.jsdelivr.net/gh/noimank/tvbox/tvboxmuti.json',
  'https://raw.githubusercontent.com/yutian81/data-source/main/txbox/duocang.json',
  'https://raw.githubusercontent.com/yutian81/data-source/main/txbox/fulidc.json',
  'https://gitee.com/heshilong2020/tv2022/raw/master/line2026.json',
  'https://jihulab.com/duomv/apps/-/raw/main/duo.json',
  'https://jihulab.com/ygbh1/box/-/raw/main/dcang/dc.json',
  'https://jihulab.com/ygbh1/box/-/raw/main/dcang/dc2.json',
  'https://raw.githubusercontent.com/txtvv/txtv/main/tvbox/cang.json',
  'https://jihulab.com/duomv/apps/-/raw/main/fast.json',
  'http://vip.56jm.cn/dwz/cangku_TVbox_fhwl'
)

$children = New-Object System.Collections.Generic.List[object]
foreach ($p in $parents) {
  try {
    $r = Invoke-WebRequest -Uri $p -TimeoutSec 20 -UseBasicParsing -Headers $UA
    $j = ([string]$r.Content) | ConvertFrom-Json -ErrorAction Stop
    $list = $null; $fmt = ''
    if ($j.PSObject.Properties.Name -contains 'urls') { $list = $j.urls; $fmt = 'urls' }
    elseif ($j.PSObject.Properties.Name -contains 'storeHouse') { $list = $j.storeHouse; $fmt = 'storeHouse' }
    if ($list) {
      foreach ($c in $list) {
        $u = if ($c.url) { $c.url } else { $c.sourceUrl }
        $n = if ($c.name) { $c.name } else { $c.sourceName }
        if ($u) { $children.Add([pscustomobject]@{ parent = $p; fmt = $fmt; name = $n; url = [string]$u }) }
      }
    }
    "PARENT OK  $fmt  n=$(@($list).Count)  $p"
  } catch { "PARENT ERR $($_.Exception.Message.Substring(0,[Math]::Min(60,$_.Exception.Message.Length)))  $p" }
}

$uniq = $children | Group-Object url | ForEach-Object { $_.Group[0] }
"children total=$($children.Count) unique=$($uniq.Count)"
$uniq | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $OutFile -Encoding UTF8

$probe = $uniq | ForEach-Object -Parallel {
  $u = $_.url
  $rec = [ordered]@{
    url = $u; name = $_.name; parent = $_.parent; ok = $false; status = 0; bytes = 0
    kind = 'FAIL'; sites = 0; t0 = 0; t1 = 0; t3 = 0; tOther = 0
    jar = 0; js = 0; py = 0; eng = 0; cms = 0; noapi = 0
    lives = 0; parses = 0; spider = ''; detail = ''
  }
  try {
    $r = Invoke-WebRequest -Uri $u -TimeoutSec $using:TimeoutSec -UseBasicParsing -Headers @{ 'User-Agent' = 'okhttp/3.15' } -MaximumRedirection 5
    $c = [string]$r.Content
    $rec.status = [int]$r.StatusCode
    $rec.bytes = [Text.Encoding]::UTF8.GetByteCount($c)
    $rec.ok = $true
    $t = $c.Trim()
    if (-not ($t.StartsWith('{') -or $t.StartsWith('['))) {
      if ($t -match '<html|<!doctype|<HTML') { $rec.kind = 'HTML' } else { $rec.kind = 'TEXT' }
      $rec.detail = $t.Substring(0, [Math]::Min(70, $t.Length)) -replace '\s+', ' '
    } else {
      $j = $t | ConvertFrom-Json -ErrorAction Stop
      $keys = @($j.PSObject.Properties.Name)
      if ($keys -contains 'urls') { $rec.kind = 'MULTI'; $rec.sites = @($j.urls).Count }
      elseif ($keys -contains 'storeHouse') { $rec.kind = 'STOREHOUSE'; $rec.sites = @($j.storeHouse).Count }
      elseif ($keys -contains 'sites') {
        $rec.kind = 'SINGLE'
        $ss = @($j.sites); $rec.sites = $ss.Count
        $rec.lives = @($j.lives).Count; $rec.parses = @($j.parses).Count
        if ($j.spider) { $rec.spider = [string]$j.spider }
        foreach ($s in $ss) {
          $ty = 0; if ($null -ne $s.type) { $ty = [int]$s.type }
          if ($ty -eq 0) { $rec.t0++ } elseif ($ty -eq 1) { $rec.t1++ } elseif ($ty -eq 3) { $rec.t3++ } else { $rec.tOther++ }
          $api = [string]$s.api
          if ($api -match '^csp_') { $rec.jar++ }
          elseif ($api -match '\.(js|mjs)(\?|$)') { $rec.js++ }
          elseif ($api -match '\.py$' -or $api -match '^py:') { $rec.py++ }
          elseif ($api -match '^(park|hgx|hpp|cat):') { $rec.eng++ }
          elseif ($api -match '^https?://') { $rec.cms++ }
          elseif ($api -eq '') { $rec.noapi++ }
          else { $rec.eng++ }
        }
      }
      else { $rec.kind = 'JSON_OTHER'; $rec.detail = ($keys -join ',') }
    }
  } catch {
    $rec.detail = $_.Exception.Message.Substring(0, [Math]::Min(70, $_.Exception.Message.Length))
  }
  [pscustomobject]$rec
} -ThrottleLimit 20

$probe | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $OutFile2 -Encoding UTF8
$probe | Group-Object kind | Select-Object Name, Count | Format-Table -AutoSize
$ok = $probe | Where-Object { $_.kind -in @('SINGLE', 'MULTI', 'STOREHOUSE') }
"alive-structural=$($ok.Count) / probe=$($probe.Count)  totalSites=$(($ok | Measure-Object sites -Sum).Sum)"
