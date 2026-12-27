# run_daily.ps1 -- unattended: run one full pipeline then exit
# usage: powershell -ExecutionPolicy Bypass -File .\scripts\run_daily.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$py = if (Get-Command py -ErrorAction SilentlyContinue) { 'py' } else { 'python' }
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Write-Host "[$stamp] daily pipeline start"
$argList = @()
if ($py -eq 'py') { $argList += '-3' }
$argList += @('-m', 'tvboxhub', '--auto', '--no-browser')
& $py $argList
$code = $LASTEXITCODE
Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] daily pipeline end, exit=$code"
exit $code