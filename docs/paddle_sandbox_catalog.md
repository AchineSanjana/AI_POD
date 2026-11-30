# Paddle sandbox catalog

These are the persistent sandbox products and prices used by the three-tier
pricing page. Each price has a seven-day free trial and requires a payment
method. The amounts below are starting values; change them in Paddle if needed.

| Tier | Product ID | Monthly price ID | Annual price ID |
| --- | --- | --- | --- |
| Starter | `pro_01m6e8yded9kd2adq3ze87vn40` | `pri_01m6e8ydpvhtw5k4rz2n3rj7v0` | `pri_01m6e8ye14s15a319jbxvmcsx5` |
| Pro | `pro_01m6e8z61gn0ewbw30xhjq8x62` | `pri_01m6e8z6ct1b51tkdkp6a0dyew` | `pri_01m6e8z6nqm7k7rcsbythtwt1c` |
| Advanced | `pro_01m6e8z70y7bmgbajbrw4h88gs` | `pri_01m6e8z78nrje6aks8nn6770v3` | `pri_01m6e8z7hy9vjfv5kzxenhnmtx` |

| Tier | Billing | USD base | UK (GBP) | Ireland (EUR) | Australia (AUD) |
| --- | --- | ---: | ---: | ---: | ---: |
| Starter | Monthly | $10 | £8 | €9 | A$14 |
| Starter | Annual | $100 | £80 | €90 | A$140 |
| Pro | Monthly | $40 | £32 | €36 | A$56 |
| Pro | Annual | $400 | £320 | €360 | A$560 |
| Advanced | Monthly | $120 | £96 | €108 | A$168 |
| Advanced | Annual | $1,200 | £960 | €1,080 | A$1,680 |

The browser displays Paddle's `formattedTotals` from `PricePreview`; these
catalog amounts are not formatted or recalculated by the pricing page. Tax and
currency conversion may change the total Paddle returns.

The sandbox notification destination for fulfillment is
`ntfset_01m6e8qtsc0e0mnde5dzy7kq0w`. Its signing secret is only in the ignored
local env file. Keep this destination, the products, and the prices as system
infrastructure.
