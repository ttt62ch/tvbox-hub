param([int]$TimeoutSec = 10)

$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

$probe = Get-Content .\childprobe.json -Raw -Encoding UTF8 | ConvertFrom-Json
$singles = $probe | Where-Object kind -eq 'SINGLE'

$rows = $singles | ForEach-Object -Parallel {
  $o = [ordered]@{ url = $_.url; name = $_.name; sites = 0; k = [ordered]@{jar=0;js=0;py=0;eng=0;cms=0;httpOther=0;none=0}; cmsHosts=@(); jarHosts=@(); sigs=@(); names=@(); err='' }
  try {
    $r = Invoke-WebRequest -Uri $_.url -TimeoutSec $using:TimeoutSec -UseBasicParsing -Headers @{ 'User-Agent' = 'okhttp/3.15' } -MaximumRedirection 5
    $raw = $r.Content
    if ($raw -is [byte[]]) { $raw = [Text.Encoding]::UTF8.GetString($raw) }
    $j = ([string]$raw) | ConvertFrom-Json -ErrorAction Stop
    if ($j.spider) {
      $sp = ([string]$j.spider) -split ';' | Select-Object -First 1
      if ($sp -match '^https?://([^/]+)') { $o.jarHosts += $matches[1].ToLower() } elseif ($sp) { $o.jarHosts += '相对路径' }
    }
    $sigs = New-Object System.Collections.Generic.List[string]
    $names = New-Object System.Collections.Generic.List[string]
    foreach ($s in @($j.sites)) {
      $api = [string]$s.api
      $sigs.Add("$api|$([string]$s.ext)")
      $names.Add([string]$s.name)
      if ($api -match '^csp_') { $o.k.jar++ }
      elseif ($api -match '\.(js|mjs)(\?|$)') { $o.k.js++ }
      elseif ($api -match '\.py(\?|$)' -or $api -match '^py:') { $o.k.py++ }
      elseif ($api -match '^(park|hgx|hpp|cat):') { $o.k.eng++ }
      elseif ($api -match '^https?://') {
        if ($api -match 'api\.php|provide/vod|/api/vod|/api/maccms|ac=videolist') { $o.k.cms++; if ($api -match '^https?://([^/]+)') { $o.cmsHosts += $matches[1].ToLower() } }
        else { $o.k.httpOther++ }
      }
      elseif ($api -eq '') { $o.k.none++ } else { $o.k.eng++ }
      if ($s.jar) { $jj = ([string]$s.jar) -split ';' | Select-Object -First 1; if ($jj -match '^https?://([^/]+)') { $o.jarHosts += $matches[1].ToLower() } }
    }
    $o.sites = @($j.sites).Count; $o.sigs = $sigs; $o.names = $names
  } catch { $o.err = $_.Exception.Message.Substring(0,[Math]::Min(50,$_.Exception.Message.Length)) }
  [pscustomobject]$o
} -ThrottleLimit 12

$ok = $rows | Where-Object { $_.sites -gt 0 }
$K = [pscustomobject]@{
  jar = ($ok | ForEach-Object { $_.k.jar } | Measure-Object -Sum).Sum
  js  = ($ok | ForEach-Object { $_.k.js }  | Measure-Object -Sum).Sum
  py  = ($ok | ForEach-Object { $_.k.py }  | Measure-Object -Sum).Sum
  eng = ($ok | ForEach-Object { $_.k.eng } | Measure-Object -Sum).Sum
  cms = ($ok | ForEach-Object { $_.k.cms } | Measure-Object -Sum).Sum
  httpOther = ($ok | ForEach-Object { $_.k.httpOther } | Measure-Object -Sum).Sum
  none = ($ok | ForEach-Object { $_.k.none } | Measure-Object -Sum).Sum
}
$sigs = $ok | ForEach-Object { $_.sigs } | Where-Object { $_ -and $_ -ne '|' }
$cmsHost = $ok | ForEach-Object { $_.cmsHosts } | Group-Object | Sort-Object Count -Descending
$jarHost = $ok | ForEach-Object { $_.jarHosts } | Group-Object | Sort-Object Count -Descending
$nameFreq = $ok | ForEach-Object { $_.names } | Where-Object { $_ } | Group-Object | Sort-Object Count -Descending

$out = [pscustomobject]@{
  okCount = @($ok).Count
  sites = ($ok | Measure-Object sites -Sum).Sum
  kind = $K
  sigTotal = $sigs.Count
  sigUnique = ($sigs | Sort-Object -Unique).Count
  cmsHostsTotal = $cmsHost.Count
  topCmsHosts = @($cmsHost | Select-Object -First 20 | ForEach-Object { [pscustomobject]@{h=$_.Name;n=$_.Count} })
  jarHostsTotal = $jarHost.Count
  topJarHosts = @($jarHost | Select-Object -First 15 | ForEach-Object { [pscustomobject]@{h=$_.Name;n=$_.Count} })
  topNames = @($nameFreq | Select-Object -First 20 | ForEach-Object { [pscustomobject]@{h=$_.Name;n=$_.Count} })
}
$out | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath .\stats2.json -Encoding UTF8

"kind: jar=$($K.jar) js=$($K.js) py=$($K.py) eng=$($K.eng) cms=$($K.cms) httpOther=$($K.httpOther) none=$($K.none)"
"sites=$($out.sites)  sig=$($out.sigTotal) uniq=$($out.sigUnique)  cmsHosts=$($out.cmsHostsTotal)  jarHosts=$($out.jarHostsTotal)"
"`n=== CMS 域名 TOP ==="; $cmsHost | Select-Object -First 12 | ForEach-Object { "  {0,3}  {1}" -f $_.Count, $_.Name }
"`n=== 站点名 TOP（跨仓重复度） ==="; $nameFreq | Select-Object -First 12 | ForEach-Object { "  {0,3}  {1}" -f $_.Count, $_.Name }
