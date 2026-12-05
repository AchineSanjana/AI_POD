# Read-only checks for the local Paddle sandbox setup. No credentials are printed.
param(
    [string]$EnvFile = '.env.paddle-feature.local',
    [int]$GatewayPort = 0
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$path = if ([IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $repo $EnvFile }
if (-not (Test-Path -LiteralPath $path)) { throw "Environment file not found: $path" }

$settings = @{}
foreach ($line in Get-Content -LiteralPath $path) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        $settings[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'")
    }
}
$required = @(
    'POSTGRES_PASSWORD', 'JWT_SECRET_KEY', 'BILLING_INTERNAL_TOKEN',
    'BILLING_SIGNING_SECRET', 'PADDLE_SANDBOX_API_KEY',
    'PADDLE_SANDBOX_CLIENT_TOKEN', 'PADDLE_SANDBOX_WEBHOOK_SECRET'
)
$missing = @($required | Where-Object { -not $settings[$_] })
if ($settings['PADDLE_ENV'] -ne 'sandbox') { $missing += 'PADDLE_ENV=sandbox' }
if ($settings['PADDLE_SANDBOX_CLIENT_TOKEN'] -notlike 'test_*') { $missing += 'sandbox client token' }
foreach ($tier in @('STARTER', 'GROWTH', 'SCALE')) {
    foreach ($interval in @('MONTH', 'YEAR')) {
        $name = "PADDLE_SANDBOX_${tier}_${interval}_PRICE_ID"
        if ($settings[$name] -notmatch '^pri_[a-z0-9]{26}$') { $missing += $name }
    }
}
if ($missing.Count) { Write-Output "Configuration: incomplete ($($missing -join ', '))" }
else { Write-Output 'Configuration: sandbox variables and six price IDs are present.' }

$port = if ($GatewayPort -gt 0) { $GatewayPort } elseif ($settings['PADDLE_GATEWAY_PORT']) {
    [int]$settings['PADDLE_GATEWAY_PORT']
} else { 8080 }
$base = "http://127.0.0.1:$port"
try {
    $catalog = Invoke-RestMethod -Uri "$base/v1/billing/public-catalog" -TimeoutSec 8
    if ($catalog.environment -eq 'sandbox' -and $catalog.tiers.Count -eq 3 -and
        $catalog.client_token -like 'test_*') {
        Write-Output "Plan API: OK at $base (Starter, Pro, Advanced)."
    } else { Write-Output 'Plan API: responded, but sandbox catalog data is incomplete.' }
} catch {
    $code = try { [int]$_.Exception.Response.StatusCode } catch { 0 }
    if ($code -eq 404) { Write-Output "Plan API: 404 at $base. Restart the backend from the latest main branch." }
    elseif ($code -eq 503) { Write-Output 'Plan API: 503. Check Docker billing and engine logs and sandbox variables.' }
    else { Write-Output "Plan API: unavailable at $base (HTTP $code). Check Docker gateway and port." }
}

try {
    $cdn = Invoke-WebRequest -Uri 'https://cdn.paddle.com/paddle/v2/paddle.js' -Method Head -TimeoutSec 12 -UseBasicParsing
    Write-Output "Paddle.js CDN: HTTP $($cdn.StatusCode) from this computer."
} catch {
    Write-Output 'Paddle.js CDN: unreachable from this computer. Check proxy, firewall, DNS, or browser blocker.'
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Output 'Webhook: Docker is not installed; check the separate local billing service and tunnel.'
    exit
}
Push-Location $repo
try {
    $ErrorActionPreference = 'Continue'
    $tunnelLogs = & docker compose --env-file $path -f compose.paddle-sandbox.yml --profile tunnel logs --no-color tunnel 2>&1
    $dockerExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($dockerExit -ne 0) {
        Write-Output 'Webhook: Docker tunnel logs are unavailable. Check Docker Desktop.'
        exit
    }
    $urls = [regex]::Matches(($tunnelLogs -join "`n"), 'https://[a-z0-9-]+\.trycloudflare\.com')
    if ($urls.Count -eq 0) {
        Write-Output 'Webhook: no running public tunnel found in Docker logs.'
        exit
    }
    $expected = $urls[$urls.Count - 1].Value + '/v1/paddle/webhook'
    try {
        $health = Invoke-WebRequest -Uri ($urls[$urls.Count - 1].Value + '/health') -Method Get -TimeoutSec 8 -UseBasicParsing
        if ($health.StatusCode -ne 200) { throw 'Tunnel health failed' }
    } catch {
        Write-Output 'Webhook: the current public tunnel is unreachable. Restart it before testing checkout.'
        exit
    }
    $id = $settings['PADDLE_SANDBOX_NOTIFICATION_SETTING_ID']
    $key = $settings['PADDLE_SANDBOX_API_KEY']
    if ($id -notmatch '^ntfset_' -or $key -notlike 'pdl_sdbx_apikey_*') {
        Write-Output 'Webhook: sandbox notification ID or API key is missing.'
        exit
    }
    try {
        $headers = @{ Authorization = "Bearer $key" }
        $result = Invoke-RestMethod -Uri "https://sandbox-api.paddle.com/notification-settings/$id" -Headers $headers -TimeoutSec 15
        $destination = $result.data
        if (-not $destination.active) { Write-Output 'Webhook: notification destination is inactive.' }
        elseif ($destination.endpoint_secret_key -ne $settings['PADDLE_SANDBOX_WEBHOOK_SECRET']) {
            Write-Output 'Webhook: signing secret does not match this notification destination.'
        } elseif ($destination.destination -ne $expected) {
            Write-Output 'Webhook: Paddle points to another tunnel. This computer will wait for confirmation until it has its own destination.'
        } else { Write-Output 'Webhook: destination and signing secret match this computer.' }
    } catch {
        Write-Output 'Webhook: could not read the notification destination from Paddle sandbox. Check API key permissions and network.'
    }
} finally { Pop-Location }
