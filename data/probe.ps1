param([string]$ListFile, [string]$OutFile, [int]$TimeoutSec = 10)

$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

$targets = Get-Content -LiteralPath $ListFile -Encoding UTF8 | Where-Object { $_.Trim() -ne '' -and -not $_.Trim().StartsWith('#') }

$results = $targets | ForEach-Object -Parallel {
    $u = $_.Trim()
    $rec = [ordered]@{ url = $u; ok = $false; status = 0; bytes = 0; ctype = ''; kind = 'FAIL'; detail = ''; head = '' }
    try {
        $r = Invoke-WebRequest -Uri $u -TimeoutSec $using:TimeoutSec -UseBasicParsing -MaximumRedirection 5 `
             -Headers @{ 'User-Agent' = 'okhttp/3.15' }
        $rec.status = [int]$r.StatusCode
        $c = $r.Content
        if ($c -is [byte[]]) { $c = [Text.Encoding]::UTF8.GetString($c) }
        $rec.bytes = [Text.Encoding]::UTF8.GetByteCount([string]$c)
        $rec.ctype = [string]$r.Headers['Content-Type']
        $rec.ok = $true
        $txt = ([string]$c).Trim()
        $rec.head = ($txt.Substring(0, [Math]::Min(160, $txt.Length)) -replace '\s+', ' ')
        if ($txt.StartsWith('{') -or $txt.StartsWith('[')) {
            try {
                $j = $txt | ConvertFrom-Json -ErrorAction Stop
                $keys = @($j.PSObject.Properties.Name)
                if ($keys -contains 'urls') { $rec.kind = 'MULTI'; $rec.detail = "urls=$(@($j.urls).Count)" }
                elseif ($keys -contains 'storeHouse') { $rec.kind = 'STOREHOUSE'; $rec.detail = "storeHouse=$(@($j.storeHouse).Count)" }
                elseif ($keys -contains 'sites') { $rec.kind = 'SINGLE'; $rec.detail = "sites=$(@($j.sites).Count);lives=$(@($j.lives).Count);parses=$(@($j.parses).Count)" }
                elseif ($keys -contains 'classes') { $rec.kind = 'SPIDER_CFG'; $rec.detail = "classes=$(@($j.classes).Count)" }
                else { $rec.kind = 'JSON_OTHER'; $rec.detail = ($keys -join ',') }
            } catch { $rec.kind = 'JSON_BROKEN'; $rec.detail = $_.Exception.Message.Substring(0, [Math]::Min(80, $_.Exception.Message.Length)) }
        }
        elseif ($txt -match '^\$#.+?#\$') { $rec.kind = 'ENCRYPTED'; $rec.detail = 'hex/AES 口令包' }
        elseif ($txt -match '<html|<HTML|<!doctype') { $rec.kind = 'HTML'; $rec.detail = '落地页/广告页/防盗链' }
        elseif ($txt -match '\$#') { $rec.kind = 'ENCRYPTED'; $rec.detail = 'hex 口令包(尾)' }
        else { $rec.kind = 'TEXT'; $rec.detail = "lines=$(($txt -split "`n").Count)" }
    } catch {
        $rec.detail = $_.Exception.Message.Substring(0, [Math]::Min(90, $_.Exception.Message.Length))
    }
    [pscustomobject]$rec
} -ThrottleLimit 16

$results | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $OutFile -Encoding UTF8
$results | Group-Object kind | Select-Object Name, Count | Format-Table -AutoSize
"total=$($results.Count) ok=$(@($results | Where-Object ok).Count)"
