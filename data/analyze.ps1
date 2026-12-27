param([int]$TimeoutSec = 10)

$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
$UA = @{ 'User-Agent' = 'okhttp/3.15' }

$probe = Get-Content .\childprobe.json -Raw -Encoding UTF8 | ConvertFrom-Json
$singles = $probe | Where-Object kind -eq 'SINGLE'

$rows = $singles | ForEach-Object -Parallel {
  $u = $_.url
  $o = [ordered]@{ url = $u; name = $_.name; sites = 0; sigs = @(); hosts = @(); jars = @(); liveUrls = @(); err = '' }
  try {
    $r = Invoke-WebRequest -Uri $u -TimeoutSec $using:TimeoutSec -UseBasicParsing -Headers @{ 'User-Agent' = 'okhttp/3.15' } -MaximumRedirection 5
    $raw = $r.Content
    if ($raw -is [byte[]]) { $raw = [Text.Encoding]::UTF8.GetString($raw) }
    $j = ([string]$raw) | ConvertFrom-Json -ErrorAction Stop
    if ($j.spider) {
      $sp = ([string]$j.spider) -split ';' | Select-Object -First 1
      if ($sp -match '^https?://([^/]+)') { $o.jars += $matches[1] }
      elseif ($sp) { $o.jars += 'relative:' + $sp }
    }
    $sigs = New-Object System.Collections.Generic.List[string]
    $hosts = New-Object System.Collections.Generic.List[string]
    foreach ($s in @($j.sites)) {
      $api = [string]$s.api; $ext = [string]$s.ext
      $sigs.Add("$api|$ext")
      if ($api -match '^https?://([^/]+)') { $hosts.Add($matches[1].ToLower()) }
      if ($s.jar) {
        $jar = ([string]$s.jar) -split ';' | Select-Object -First 1
        if ($jar -match '^https?://([^/]+)') { $o.jars += $matches[1] }
      }
    }
    foreach ($l in @($j.lives)) {
      if ($l.url) { $o.liveUrls += ([string]$l.url) }
    }
    $o.sites = @($j.sites).Count
    $o.sigs = $sigs
    $o.hosts = $hosts
  } catch { $o.err = $_.Exception.Message.Substring(0, [Math]::Min(60, $_.Exception.Message.Length)) }
  [pscustomobject]$o
} -ThrottleLimit 12

$okRows = $rows | Where-Object { $_.sites -gt 0 }
$allSigs = $okRows | ForEach-Object { $_.sigs } | Where-Object { $_ -and $_ -ne '|' }
$uniqSigs = $allSigs | Sort-Object -Unique
$hostCount = $okRows | ForEach-Object { $_.hosts } | Group-Object | Sort-Object Count -Descending
$jarCount = $okRows | ForEach-Object { $_.jars } | Group-Object | Sort-Object Count -Descending
$liveUnion = $okRows | ForEach-Object { $_.liveUrls } | Sort-Object -Unique

$liveFmt = [pscustomobject]@{
  m3u   = @($liveUnion | Where-Object { $_ -match '\.m3u8?$' }).Count
  txt   = @($liveUnion | Where-Object { $_ -match '\.txt$' }).Count
  php   = @($liveUnion | Where-Object { $_ -match '\.php' }).Count
  json  = @($liveUnion | Where-Object { $_ -match '\.json$' }).Count
  other = @($liveUnion | Where-Object { $_ -notmatch '\.(m3u8?|txt|json)$' -and $_ -notmatch '\.php' }).Count
  total = $liveUnion.Count
}

$stats = [pscustomobject]@{
  generated   = (Get-Date).ToString('yyyy-MM-dd HH:mm')
  childTotal  = @($probe).Count
  childAlive  = @($probe | Where-Object { $_.kind -in @('SINGLE','MULTI','STOREHOUSE') }).Count
  singleCount = @($singles).Count
  singleOk    = @($okRows).Count
  sitesTotal  = ($okRows | Measure-Object sites -Sum).Sum
  sigTotal    = $allSigs.Count
  sigUnique   = $uniqSigs.Count
  topHosts    = @($hostCount | Select-Object -First 25 | ForEach-Object { [pscustomobject]@{ host = $_.Name; n = $_.Count } })
  topJars     = @($jarCount | Select-Object -First 20 | ForEach-Object { [pscustomobject]@{ host = $_.Name; n = $_.Count } })
  liveFmt     = $liveFmt
  liveUnique  = $liveUnion.Count
  hostsTotal  = $hostCount.Count
  rows        = @($okRows | Sort-Object sites -Descending | ForEach-Object { [pscustomobject]@{ url = $_.url; name = $_.name; sites = $_.sites } })
}
$stats | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath .\stats.json -Encoding UTF8

"singleOk=$($stats.singleOk)  sites=$($stats.sitesTotal)  sig=$($stats.sigTotal)  uniqSig=$($stats.sigUnique)  cmsHosts=$($stats.hostsTotal)  liveUnion=$($stats.liveUnique)"
"liveFmt: m3u=$($liveFmt.m3u) txt=$($liveFmt.txt) php=$($liveFmt.php) json=$($liveFmt.json) other=$($liveFmt.other)"
"`n=== TOP CMS host ==="
$hostCount | Select-Object -First 15 | ForEach-Object { "  {0,3}  {1}" -f $_.Count, $_.Name }
"`n=== TOP jar host ==="
$jarCount | Select-Object -First 12 | ForEach-Object { "  {0,3}  {1}" -f $_.Count, $_.Name }
