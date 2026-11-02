param([string]$EnvFile = '.env.paddle-sandbox.local')

$ErrorActionPreference = 'Stop'
$envPath = [IO.Path]::GetFullPath((Join-Path (Get-Location) $EnvFile))
$settings = [IO.File]::ReadAllText($envPath)
$key = [regex]::Match($settings, '(?m)^PADDLE_SANDBOX_API_KEY=(.+)$').Groups[1].Value.Trim()
if (-not $key.StartsWith('pdl_sdbx_apikey_')) { throw 'Paddle sandbox API key is missing' }
$headers = @{ Authorization = "Bearer $key" }
$base = 'https://sandbox-api.paddle.com'

function Save-LocalSetting([string]$name, [string]$value) {
    $current = [IO.File]::ReadAllText($envPath)
    $pattern = '(?m)^' + [regex]::Escape($name) + '=.*$'
    if ([regex]::IsMatch($current, $pattern)) {
        $current = [regex]::Replace($current, $pattern, "$name=$value")
    } else {
        $current = $current.TrimEnd() + "`r`n$name=$value`r`n"
    }
    [IO.File]::WriteAllText($envPath, $current, [Text.UTF8Encoding]::new($false))
}

function Get-Entities([string]$path) {
    return @( (Invoke-RestMethod -Method Get -Uri "$base/$path`?per_page=200" -Headers $headers).data )
}

function New-Entity([string]$path, [hashtable]$body) {
    return (Invoke-RestMethod -Method Post -Uri "$base/$path" -Headers $headers `
        -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 12)).data
}

# Amounts are in minor units. Overrides are starting prices for local markets.
$tiers = @(
    @{ code = 'starter'; name = 'Starter'; usd = @(1000, 10000); gbp = @(800, 8000); eur = @(900, 9000); aud = @(1400, 14000) },
    @{ code = 'growth'; name = 'Pro'; usd = @(4000, 40000); gbp = @(3200, 32000); eur = @(3600, 36000); aud = @(5600, 56000) },
    @{ code = 'scale'; name = 'Advanced'; usd = @(12000, 120000); gbp = @(9600, 96000); eur = @(10800, 108000); aud = @(16800, 168000) }
)

$products = @(Get-Entities 'products')
$prices = @(Get-Entities 'prices')
foreach ($tier in $tiers) {
    $product = $products | Where-Object { $_.name -eq $tier.name -and $_.status -eq 'active' } | Select-Object -First 1
    if (-not $product) {
        $product = New-Entity 'products' @{ name = $tier.name; tax_category = 'saas'; description = "AI POD $($tier.name) recommendation plan" }
        $products += $product
    }
    Write-Output "product $($tier.name) $($product.id)"
    foreach ($interval in @('month', 'year')) {
        $i = if ($interval -eq 'month') { 0 } else { 1 }
        $price = $prices | Where-Object {
            $_.product_id -eq $product.id -and $_.status -eq 'active' -and
            $_.billing_cycle.interval -eq $interval -and $_.trial_period.frequency -eq 7 -and
            $_.unit_price.amount -eq [string]$tier.usd[$i]
        } | Select-Object -First 1
        if (-not $price) {
            $overrides = @(
                @{ country_codes = @('GB'); unit_price = @{ amount = [string]$tier.gbp[$i]; currency_code = 'GBP' } },
                @{ country_codes = @('IE'); unit_price = @{ amount = [string]$tier.eur[$i]; currency_code = 'EUR' } },
                @{ country_codes = @('AU'); unit_price = @{ amount = [string]$tier.aud[$i]; currency_code = 'AUD' } }
            )
            $price = New-Entity 'prices' @{
                product_id = $product.id
                name = "$($tier.name) $interval"
                description = "$($tier.name) $interval subscription with 7-day free trial"
                unit_price = @{ amount = [string]$tier.usd[$i]; currency_code = 'USD' }
                unit_price_overrides = $overrides
                billing_cycle = @{ interval = $interval; frequency = 1 }
                trial_period = @{ interval = 'day'; frequency = 7; requires_payment_method = $true }
                tax_mode = 'account_setting'
                quantity = @{ minimum = 1; maximum = 1 }
            }
            $prices += $price
        }
        Save-LocalSetting "PADDLE_SANDBOX_$($tier.code.ToUpper())_$($interval.ToUpper())_PRICE_ID" $price.id
        Write-Output "price $($tier.name) $interval $($price.id)"
    }
}
