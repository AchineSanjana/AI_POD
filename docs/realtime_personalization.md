# Immediate recommendations from shopper activity

The existing trained model is still the baseline. Training all four candidate models after every view would make the tracking API slow and expensive. AI-POD now stores recent `view`, `click`, `add_to_cart`, and `purchase` actions for seven days and adjusts the **next** recommendation response for that session or known customer. A viewed or clicked product stays eligible and receives a direct interest boost; related products in the same category also move up. Viewing is not proof of purchase, so no product is automatically removed solely because of a tracked action. This is an online ranking update, not a full model retrain. The normal tracking worker and scheduled retraining continue to incorporate durable interactions into future models.

## Request flow

1. The browser SDK sends `POST /v1/track` with the tenant's public key, a session ID, an optional customer ID, and a product ID. The API validates the event and, in production, accepts it to SQS before updating the recent-activity store.
2. The SDK sends `X-Session-ID` on `GET /v1/recommendations`. The API reads the newest events for that tenant and session, combines them with any identified customer events, and re-ranks model or fallback candidates before responding. A product detail page can also send `context_product_id` to get related items in the same response, even before the view event is processed.
3. For a new shopper, the response remains marked `fallback: true` until a model knows that customer. Session activity can still make the fallback more relevant. This prevents session re-ranking alone from being counted as a billable model-backed personalized response.

The same shopper must keep the same session ID on tracking and recommendation requests. The SDK does this automatically. Direct API callers should send `X-Session-ID` themselves. If a shopper signs in, send both `session_id` and `customer_id` in later tracking events so recent anonymous activity can be combined with the known customer.

Example:

```http
POST /v1/track
X-API-Key: pk-company-example
Content-Type: application/json

{"event_type":"view","session_id":"browser-session-42","customer_id":null,"product_id":"shirt-blue"}
```

Then request recommendations with `X-Session-ID: browser-session-42`. The next response can prefer related products without waiting for retraining. A view is not a purchase; product-page views should use `view`, recommendation-card clicks should use `click`, cart actions use `add_to_cart`, and completed checkout uses `purchase`.

## Show related products on a product detail page

The company's website places a container below the product details and decides how its product cards look and where they link. AI-POD supplies ranked product IDs and names. The website should use those IDs to connect to its own product pages, images, prices, and stock data.

```html
<div id="related-products"></div>
<script src="https://YOUR-AI-POD-HOST/static/sdk.js" data-tenant-key="pk-YOUR-PUBLIC-KEY"></script>
<script>
  const currentProductId = 'shirt-blue'; // Use the actual product ID from this page.
  AIPod.track('view', currentProductId);
  const related = AIPod.getRecommendations(null, {
    contextProductId: currentProductId,
    topN: 4
  });
  AIPod.renderWidget('related-products', related, {
    title: 'You may also like',
    onProductClick(product) {
      window.location.href = '/products/' + encodeURIComponent(product.product_id);
    }
  });
</script>
```

The current shirt is excluded from **this related-products widget** so it does not recommend the page the shopper already opened. It remains eligible in later general recommendations. With a catalog containing `category`, another shirt or clothing item in that category is promoted. If the catalog also has a `brand` field, a matching brand gets an additional boost. A category and brand are hints, not purchase predictions. The same request works directly with `GET /v1/recommendations?customer_id=guest&context_product_id=shirt-blue&top_n=4` and the tenant's public key. The site's product detail page should call this endpoint each time a product changes.

## Local and deployed storage

Local development uses a bounded in-memory store by default. It reacts immediately within one API process and resets on restart. Production and S3 mode never use process memory for this feature. To enable it across replicas, deploy `infrastructure/realtime_activity.yaml`, set `REALTIME_PERSONALIZATION_ENABLED=true` and `REALTIME_ACTIVITY_TABLE=<table name>` on every API replica, and grant the API role only `dynamodb:PutItem` and `dynamodb:Query` on that table. Use the same AWS Region as the table. The table has on-demand billing, server-side encryption, and seven-day TTL. Reads filter expired entries even before DynamoDB physically removes them.

If the shared store is unavailable, tracking remains accepted when the durable tracking queue accepts the event, but the next recommendation uses the baseline model or popularity fallback. Alert on realtime-store errors before promising a strict freshness guarantee. The new activity store contains session/customer identifiers and product actions, so restrict access and retention; billing telemetry remains PII-free and separate.

## Limits

This version uses product categories and, when available, brands for the immediate adjustment. It does not incrementally train model weights, infer similarity from product images/text, or guarantee useful recommendations when the tenant has no catalog or no related products. It considers at most 20 recent actions per subject and 250 related catalog candidates per request. Measure latency and relevance on real tenant data before making a production SLA claim.
