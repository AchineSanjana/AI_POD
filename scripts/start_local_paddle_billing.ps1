# Start the existing sandbox billing stack for the React plans page.
# Run from anywhere: .\scripts\start_local_paddle_billing.ps1
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$envFile = @('.env.paddle-machine.local', '.env.paddle-feature.local', '.env.paddle-sandbox.local') |
    ForEach-Object { Join-Path $repo $_ } |
    Where-Object { Test-Path -LiteralPath $_ } |
    Select-Object -First 1
if (-not $envFile) {
    throw 'Create .env.paddle-sandbox.local with the values from .env.paddle-sandbox.example.'
}
$envName = Split-Path -Leaf $envFile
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
$existingPort = docker compose --env-file $envName -f compose.paddle-sandbox.yml port gateway 80 2>$null
if ($LASTEXITCODE -eq 0 -and $existingPort -match ':(\d+)\s*$') {
    # Keep the running gateway port during recovery so existing local accounts
    # and browser sessions are not interrupted by a gateway recreation.
    $gatewayPort = [int]$matches[1]
} else {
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
}
$env:PADDLE_GATEWAY_PORT = [string]$gatewayPort
Push-Location $repo
try {
    docker compose --env-file $envName -f compose.paddle-sandbox.yml up -d --wait db
    if ($LASTEXITCODE -ne 0) { throw 'The billing database could not start.' }
    docker compose --env-file $envName -f compose.paddle-sandbox.yml exec -T db psql -U aipod -d aipod -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/01-billing.sql
    if ($LASTEXITCODE -ne 0) { throw 'The additive billing schema could not be applied.' }
    docker compose --env-file $envName -f compose.paddle-sandbox.yml up -d --build billing engine gateway
    if ($LASTEXITCODE -ne 0) { throw 'The Paddle sandbox stack could not start. Check docker compose logs.' }
    # A running Quick Tunnel can be healthy or expired. Keep a healthy one so
    # rerunning this script does not interrupt a pending Paddle delivery.
    $tunnelUrl = $null
    $tunnelLogs = docker compose --env-file $envName -f compose.paddle-sandbox.yml --profile tunnel logs --no-color --tail 80 tunnel 2>&1
    $urls = [regex]::Matches(($tunnelLogs -join "`n"), 'https://[a-z0-9-]+\.trycloudflare\.com')
    if ($urls.Count -gt 0) {
        $candidate = $urls[$urls.Count - 1].Value
        try {
            $health = Invoke-WebRequest -Uri "$candidate/health" -UseBasicParsing -TimeoutSec 8
            if ($health.StatusCode -eq 200) { $tunnelUrl = $candidate }
        } catch { }
    }
    if (-not $tunnelUrl) {
        docker compose --env-file $envName -f compose.paddle-sandbox.yml --profile tunnel up -d --no-deps --force-recreate tunnel
        if ($LASTEXITCODE -ne 0) { throw 'The local webhook tunnel could not start.' }
    }
    for ($attempt = 0; -not $tunnelUrl -and $attempt -lt 60; $attempt++) {
        $tunnelLogs = docker compose --env-file $envName -f compose.paddle-sandbox.yml --profile tunnel logs --no-color --tail 80 tunnel 2>&1
        $urls = [regex]::Matches(($tunnelLogs -join "`n"), 'https://[a-z0-9-]+\.trycloudflare\.com')
        if ($urls.Count -gt 0) {
            $candidate = $urls[$urls.Count - 1].Value
            try {
                $health = Invoke-WebRequest -Uri "$candidate/health" -UseBasicParsing -TimeoutSec 8
                if ($health.StatusCode -eq 200) { $tunnelUrl = $candidate; break }
            } catch { }
        }
        Start-Sleep -Seconds 2
    }
    if (-not $tunnelUrl) { throw 'The tunnel did not provide a reachable public URL. Check docker compose logs tunnel.' }
    docker compose --env-file $envName -f compose.paddle-sandbox.yml exec -T billing python -m billing_service.sync_webhook "$tunnelUrl/v1/paddle/webhook"
    if ($LASTEXITCODE -ne 0) { throw 'Paddle webhook destination could not be synchronized.' }
    docker compose --env-file $envName -f compose.paddle-sandbox.yml exec -T billing python -m billing_service.replay_pending
    if ($LASTEXITCODE -ne 0) { throw 'Could not check pending sandbox confirmations. Check Paddle notification permissions.' }
    Write-Host "Sandbox billing, engine, and React app are running at http://127.0.0.1:$gatewayPort."
    Write-Host 'Open that address, sign in, then check Plans and billing.'
} finally {
    Pop-Location
}
