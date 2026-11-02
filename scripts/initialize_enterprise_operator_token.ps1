param([string]$EnvFile = '.env.paddle-sandbox.local')

$ErrorActionPreference = 'Stop'
$envPath = [IO.Path]::GetFullPath((Join-Path (Get-Location) $EnvFile))
$current = [IO.File]::ReadAllText($envPath)
$name = 'BILLING_OPERATOR_TOKEN'
$match = [regex]::Match($current, '(?m)^BILLING_OPERATOR_TOKEN=(.*)$')
if ($match.Success -and $match.Groups[1].Value.Trim().Length -ge 32) {
    Write-Output 'Enterprise operator token already configured.'
    exit 0
}
$bytes = [byte[]]::new(32)
$rng = [Security.Cryptography.RNGCryptoServiceProvider]::new()
$rng.GetBytes($bytes)
$rng.Dispose()
$token = ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
if ($match.Success) {
    $current = [regex]::Replace($current, '(?m)^BILLING_OPERATOR_TOKEN=.*$', "$name=$token")
} else {
    $current = $current.TrimEnd() + "`r`n$name=$token`r`n"
}
[IO.File]::WriteAllText($envPath, $current, [Text.UTF8Encoding]::new($false))
Write-Output 'Enterprise operator token configured in the ignored local env file.'
