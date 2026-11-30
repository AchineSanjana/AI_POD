# Start the existing sandbox billing stack for the React plans page.
# Run from anywhere: .\scripts\start_local_paddle_billing.ps1
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $repo '.env.paddle-feature.local'
if (-not (Test-Path -LiteralPath $envFile)) {
    throw 'Create .env.paddle-feature.local with the sandbox values from .env.paddle-sandbox.example.'
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker is not installed. Follow docs/run_full_app_without_docker.md instead.'
}
$ErrorActionPreference = 'Continue'
docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
$ErrorActionPreference = 'Stop'
if ($LASTEXITCODE -ne 0) {
    throw 'Docker Desktop is stopped. Start it, then run this script again.'
}
$portSetting = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^PADDLE_GATEWAY_PORT=' } | Select-Object -Last 1
$configuredPort = if ($env:PADDLE_GATEWAY_PORT) { $env:PADDLE_GATEWAY_PORT } elseif ($portSetting) { ($portSetting -split '=', 2)[1].Trim() } else { '8080' }
if (-not $configuredPort) { $configuredPort = '8080' }
if ($configuredPort -notmatch '^\d{1,5}$' -or [int]$configuredPort -lt 1 -or [int]$configuredPort -gt 65535) {
    throw 'PADDLE_GATEWAY_PORT must be a valid TCP port.'
}
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, [int]$configuredPort)
try {
    $listener.Start()
    $gatewayPort = [int]$configuredPort
} catch {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $gatewayPort = $listener.LocalEndpoint.Port
    Write-Host "Port $configuredPort is unavailable; using $gatewayPort for this local run."
} finally {
    $listener.Stop()
}
$env:PADDLE_GATEWAY_PORT = [string]$gatewayPort
Push-Location $repo
try {
    docker compose --env-file .env.paddle-feature.local -f compose.paddle-sandbox.yml up -d --build db billing engine gateway
    if ($LASTEXITCODE -ne 0) { throw 'The Paddle sandbox stack could not start. Check docker compose logs.' }
    Write-Host "Sandbox billing, engine, and React app are running at http://127.0.0.1:$gatewayPort."
    Write-Host 'Open that address, sign in, then check Plans and billing.'
} finally {
    Pop-Location
}
