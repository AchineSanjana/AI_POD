# LIFESTORE personalized offers integration

This branch adds promotions to the existing recommendation service. LIFESTORE controls the prices and promotion dates. AI POD ranks currently valid offers using the same customer recommendation profile used for ordinary products. The LIFESTORE site is maintained outside this repository, so its team must place the snippet below on the site.

## Data to send us

Send a UTF-8 CSV catalog (one row per product) through the existing Catalog upload screen, or create/edit products there. Keep the same `product_id` across catalog updates and customer events. Prices are decimal amounts in **one agreed store currency**; the catalog has no per-product currency conversion. Configure `data-currency` and `data-locale` in the snippet to match the catalog.

| Field | Format | Purpose |
| --- | --- | --- |
| `product_id` | Unique text, such as `PHONE-101` | Joins product and interaction data |
| `product_name` | Text | Card title |
| `category` | Text | Related-interest ranking |
| `brand` | Text, optional | Related-interest ranking |
| `status` | `active` or `archived` | Archived products are excluded |
| `in_stock` | `1` or `0` | Out-of-stock products are excluded when stock filtering is enabled |
| `price` | Decimal, such as `299.99` | Regular price |
| `image_url` | HTTPS URL, optional | Product image |
| `product_url` | HTTPS URL, optional | LIFESTORE product page |
| `description` | Text, optional | Catalog description |
| `offer_price` | Decimal below `price`, optional | Promotional price; blank removes the offer |
| `offer_label` | Text, up to 80 characters, optional | Badge such as `Weekend deal` |
| `offer_start_at` | ISO 8601 with timezone, optional | First time the offer can appear, e.g. `2026-12-01T00:00:00Z` |
| `offer_end_at` | ISO 8601 with timezone, optional | Offer disappears at this time |

Example CSV:

```csv
product_id,product_name,category,brand,status,in_stock,price,image_url,product_url,offer_price,offer_label,offer_start_at,offer_end_at
PHONE-101,Example Phone,Phones,ExampleCo,active,1,299.99,https://lifestore.example/images/phone.jpg,https://lifestore.example/products/phone-101,249.99,Weekend deal,2026-12-01T00:00:00Z,2026-12-08T00:00:00Z
```

For personalization, LIFESTORE must also share a stable **pseudonymous customer ID** across browsing, cart, and purchase events. Do not send names, emails, card data, or addresses to the recommendation endpoint. The existing SDK sends `event_type` (`view`, `click`, `add_to_cart`, `purchase`), `product_id`, `customer_id`, and ISO timestamp. For activity attributed to an offer, include `source: "offer"` and the response `rec_id`. Send purchase events only after an actual completed order. The existing data onboarding path can also ingest historical customer/product interactions for model training; align the product and customer IDs with the live SDK IDs.

## Storefront placement

Use the tenant's **public** `pk-` key in the browser. Keep its private `sk-` key on the server. Replace the example API host, key, and currency with the real values.

```html
<script src="https://api.example.com/sdk.js"
        data-tenant-key="pk-YOUR_PUBLIC_KEY"
        data-currency="LKR" data-locale="en-LK"></script>
<div id="lifestore-offers"></div>
<script>
  // Use the same customer ID used for browsing and order events.
  const customerId = window.lifestoreCustomerId || 'guest';
  AIPod.identify(customerId);
  const offers = AIPod.getOffers(customerId, { topN: 4 });
  AIPod.renderWidget('lifestore-offers', offers, {
    title: 'Offers for you',
    onProductClick: (product) => {
      if (product.product_url) window.location.href = product.product_url;
    }
  });

  // On successful checkout, for every purchased product that came from the offer list:
  // AIPod.track('purchase', purchasedProductId, { source: 'offer', rec_id: offerRecId });
</script>
```

The widget adjusts to narrow screens. It tracks clicks automatically. The returned offer object contains `label`, `regular_price`, `offer_price`, `discount_percent`, and `ends_at`. LIFESTORE should use the **current price in its own checkout system** as the final charging authority; AI POD shows a promotional recommendation and does not change checkout prices.

The Analytics screen shows offer requests, clicks, add-to-carts, purchases, and CTR. A click counts toward CTR when its `rec_id` matches an offer response. Tracking `add_to_cart` and `purchase` with `source: "offer"` is needed for the remaining two counts. Offer times are evaluated in UTC; expired, future, invalid, archived, and out-of-stock offers are not returned. If the model has no customer history, offers use the existing fallback ranking and the API marks `fallback: true`.
