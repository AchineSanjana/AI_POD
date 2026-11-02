param([string]$EnvFile = '.env.paddle-sandbox.local')

$ErrorActionPreference = 'Stop'
$envPath = [IO.Path]::GetFullPath((Join-Path (Get-Location) $EnvFile))
$settings = [IO.File]::ReadAllText($envPath)
$key = [regex]::Match($settings, '(?m)^PADDLE_SANDBOX_API_KEY=(.+)$').Groups[1].Value.Trim()
if (-not $key.StartsWith('pdl_sdbx_apikey_')) { throw 'Paddle sandbox API key is missing' }
$headers = @{ Authorization = "Bearer $key" }
$base = 'https://sandbox-api.paddle.com'
$products = @((Invoke-RestMethod -Method Get -Uri "$base/products?per_page=200" -Headers $headers).data)
$enterprise = $products | Where-Object { $_.name -eq 'AI-POD Enterprise' -and $_.status -eq 'active' } | Select-Object -First 1
if (-not $enterprise) {
    $body = @{ name = 'AI-POD Enterprise'; tax_category = 'saas'; description = 'Negotiated AI-POD Enterprise recommendation plan' } | ConvertTo-Json
    $enterprise = (Invoke-RestMethod -Method Post -Uri "$base/products" -Headers $headers -ContentType 'application/json' -Body $body).data
}
$current = [IO.File]::ReadAllText($envPath)
$name = 'PADDLE_SANDBOX_ENTERPRISE_PRODUCT_ID'
$pattern = '(?m)^' + $name + '=.*$'
if ([regex]::IsMatch($current, $pattern)) {
    $current = [regex]::Replace($current, $pattern, "$name=$($enterprise.id)")
} else {
    $current = $current.TrimEnd() + "`r`n$name=$($enterprise.id)`r`n"
}
[IO.File]::WriteAllText($envPath, $current, [Text.UTF8Encoding]::new($false))
Write-Output "Enterprise sandbox product: $($enterprise.id)"
