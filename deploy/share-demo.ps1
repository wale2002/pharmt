param(
    [Parameter(Mandatory = $true)][string]$AllowedMail,
    [int]$Port = 8765,
    [string]$CloudflaredPath = ''
)
$ErrorActionPreference = 'Stop'
if (-not $CloudflaredPath) {
    $command = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($command) { $CloudflaredPath = $command.Source }
}
if (-not $CloudflaredPath -or -not (Test-Path -LiteralPath $CloudflaredPath)) {
    throw 'Install cloudflared from https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/ or pass -CloudflaredPath.'
}
if ($AllowedMail -notmatch '@') { throw 'Provide one or more allowed email addresses.' }
try {
    $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -TimeoutSec 5
    if ($response.StatusCode -ne 200) { throw 'The app did not respond.' }
} catch { throw "Start GardenOps on port $Port first with .\start.ps1. $($_.Exception.Message)" }
Write-Host 'Starting a temporary protected demo URL. Stop this command to close access.'
& $CloudflaredPath tunnel --url "http://127.0.0.1:$Port" --allowed-mail $AllowedMail
