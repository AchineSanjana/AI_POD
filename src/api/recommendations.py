"""Domain-agnostic recommendations API endpoints.

Driven by CustomerSchema, ProductSchema, and tenant configuration.
"""

from collections import Counter
import csv
import io
import logging
import secrets
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from src.api.auth import get_current_tenant, get_key_record
from src.api.rate_limiter import check_rate_limit
from src.api.schemas import (
    RecommendationItem,
    RecommendationRequest,
    RecommendationsResponse,
    SampleCustomersResponse,
    SimilarProductsResponse,
)
from src.catalog.active_set import get_active_catalog
from src.catalog.offer_signals import customer_offer_signals
from src.catalog.promotions import active_offer, rank_offers
from src.monetization.access import personalization_allowed
from src.similarity import find_similar_products
from src.similarity.demo_catalog import TelcoDemoStorage
from src.storage import get_storage_backend
from src.storage.base_storage import StorageBackend
from src.telemetry import record_recommendation
from src.utils.config import get_tenant_auth_mapping, get_tenant_config, load_config, resolve_path
from src.utils.persistence import load_model as persistence_load_model

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/recommendations",
    tags=["recommendations"],
    dependencies=[Depends(check_rate_limit(scope="recommendations"))],
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# In-memory tenant model cache: {tenant_id: loaded_model}
MODEL_CACHE: dict[str, Any] = {}
# Multi-worker cache tracking: {tenant_id: {"version_marker": marker, "model_path": path, "last_checked": timestamp}}
MODEL_CACHE_METADATA: dict[str, dict[str, Any]] = {}


def clear_model_cache() -> None:
    """Clear the in-memory tenant model cache (useful for testing)."""
    MODEL_CACHE.clear()
    MODEL_CACHE_METADATA.clear()


# Alias for backward compatibility
resolve_tenant_id = get_current_tenant


def get_model_for_tenant(
    tenant_id: str, storage: StorageBackend | None = None
) -> Any:
    """Retrieve tenant model from cache or load lazily from storage backend.

    Maintains a 30-second TTL on the storage version marker to ensure cache
    coherency across multiple uvicorn worker processes.
    """
    import time

    if storage is None:
        config = load_config()
        storage = get_storage_backend(config)

    now = time.time()
    meta = MODEL_CACHE_METADATA.get(tenant_id)

    if tenant_id in MODEL_CACHE:
        # Check if 30-second verification interval has passed
        if meta is not None and (now - meta.get("last_checked", 0.0) < 30.0):
            return MODEL_CACHE[tenant_id]

        target_path = (meta.get("model_path") if meta else None) or f"models/{tenant_id}/final_model.joblib"
        if not storage.exists(target_path) and tenant_id == "telco_default":
            legacy_path = "models/final_model.joblib"
            if storage.exists(legacy_path):
                target_path = legacy_path

        current_marker = storage.get_version_marker(target_path)
        if (
            meta is not None
            and current_marker is not None
            and current_marker == meta.get("version_marker")
        ):
            meta["last_checked"] = now
            return MODEL_CACHE[tenant_id]

    model_path = f"models/{tenant_id}/final_model.joblib"
    if not storage.exists(model_path) and tenant_id == "telco_default":
        legacy_path = "models/final_model.joblib"
        if storage.exists(legacy_path):
            model_path = legacy_path

    if not storage.exists(model_path):
        MODEL_CACHE.pop(tenant_id, None)
        MODEL_CACHE_METADATA.pop(tenant_id, None)
        raise HTTPException(
            status_code=404,
            detail=(
                f"No trained model found for tenant '{tenant_id}'. "
                "Run the pipeline for this tenant first."
            ),
        )

    model = persistence_load_model(model_path, storage=storage)
    marker = storage.get_version_marker(model_path)
    MODEL_CACHE[tenant_id] = model
    MODEL_CACHE_METADATA[tenant_id] = {
        "version_marker": marker,
        "model_path": model_path,
        "last_checked": now,
    }
    return model


def load_model(tenant_id: str = "telco_default") -> Any:
    """Backward compatibility wrapper for loading tenant model."""
    return get_model_for_tenant(tenant_id)


def _get_model_tables(
    tenant_id: str, storage: StorageBackend | None = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if storage is None:
        config = load_config()
        storage = get_storage_backend(config)

    model = get_model_for_tenant(tenant_id, storage=storage)

    customers = getattr(model, "customers_", None)
    products = getattr(model, "products_", None)

    if customers is None or products is None:
        cust_path = f"data/processed/{tenant_id}/customers.csv"
        prod_path = f"data/processed/{tenant_id}/products.csv"
        if storage.exists(cust_path) and storage.exists(prod_path):
            if customers is None:
                customers = pd.read_csv(io.BytesIO(storage.read_file(cust_path)))
            if products is None:
                products = pd.read_csv(io.BytesIO(storage.read_file(prod_path)))
        else:
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Trained model for tenant '{tenant_id}' is missing "
                    "embedded customer/product tables"
                ),
            )

    if "customerID" in customers.columns:
        customers = customers.rename(columns={"customerID": "customer_id"})

    return customers.copy(), products.copy()


def is_tenant_trained(tenant_id: str, storage: StorageBackend | None = None) -> bool:
    """Return True if a trained model exists for the given tenant."""
    if tenant_id in MODEL_CACHE:
        return True
    if storage is None:
        config = load_config()
        storage = get_storage_backend(config)

    model_path = f"models/{tenant_id}/final_model.joblib"
    if storage.exists(model_path):
        return True
    if tenant_id == "telco_default" and storage.exists("models/final_model.joblib"):
        return True
    return False


def _get_active_popular_products(
    tenant_id: str,
    counter: Counter[str],
    active_set: dict[str, dict[str, Any]],
    exclude_ids: set[str],
    needed: int,
) -> list[str]:
    """Return list of active product IDs ordered by popularity, excluding exclude_ids."""
    result: list[str] = []
    # 1. From popularity counter among active products
    sorted_items = sorted(counter.items(), key=lambda x: (-x[1], x[0]))
    for pid, _ in sorted_items:
        pid_str = str(pid).strip()
        if pid_str in active_set and pid_str not in exclude_ids and pid_str not in result:
            result.append(pid_str)
            if len(result) >= needed:
                return result

    # 2. If still needed, fill from any remaining active products in active_set
    for pid in sorted(active_set.keys()):
        pid_str = str(pid).strip()
        if pid_str not in exclude_ids and pid_str not in result:
            result.append(pid_str)
            if len(result) >= needed:
                return result

    return result


def _get_fallback_recommendations(
    tenant_id: str,
    top_n: int,
    storage: StorageBackend | None = None,
    active_set: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Generate popularity-based fallback recommendations for an untrained tenant or customer cold-start."""
    if storage is None:
        config = load_config()
        storage = get_storage_backend(config)

    counter: Counter[str] = Counter()

    # 1. Check interactions file in processed storage
    interactions_path = f"data/processed/{tenant_id}/interactions.csv"
    if storage.exists(interactions_path):
        try:
            content = storage.read_file(interactions_path)
            idf = pd.read_csv(io.BytesIO(content))
            prod_col = "product_id" if "product_id" in idf.columns else (
                "item_id" if "item_id" in idf.columns else (
                    "StockCode" if "StockCode" in idf.columns else None
                )
            )
            if prod_col is None and len(idf.columns) >= 2:
                prod_col = idf.columns[1]

            if prod_col and prod_col in idf.columns:
                counter.update(idf[prod_col].dropna().astype(str).tolist())
        except Exception as exc:
            logger.warning("Failed reading interactions for fallback (%s): %s", tenant_id, exc)

    # 2. Check in-memory tracking queue stub
    try:
        from src.api.tracking import get_queued_events

        for ev in get_queued_events(tenant_id):
            pid = ev.get("product_id")
            if pid:
                counter[str(pid)] += 1
    except Exception:
        pass

    # 3. Check if tenant has raw/adapter data if counter is still empty
    if not counter:
        try:
            cfg = load_config()
            if tenant_id in cfg.get("tenants", {}):
                from src.data.adapters.generic_config_adapter import GenericConfigAdapter

                t_cfg = get_tenant_config(cfg, tenant_id)
                adapter = GenericConfigAdapter(t_cfg, storage=storage)
                idf = adapter.to_interactions()
                prod_col = "product_id" if "product_id" in idf.columns else None
                if prod_col and prod_col in idf.columns:
                    counter.update(idf[prod_col].dropna().astype(str).tolist())
        except Exception:
            pass

    # Candidate over-fetch when filtering by active_set
    candidate_k = min(100, max(top_n * 3, 10)) if active_set is not None else top_n
    sorted_items = sorted(counter.items(), key=lambda x: (-x[1], x[0]))
    candidate_pids = [str(pid).strip() for pid, _ in sorted_items[:candidate_k]]

    if active_set is not None:
        # Filter candidates to active catalogue items only
        filtered_pids = [pid for pid in candidate_pids if pid in active_set]
        if len(filtered_pids) < top_n:
            top_up = _get_active_popular_products(
                tenant_id=tenant_id,
                counter=counter,
                active_set=active_set,
                exclude_ids=set(filtered_pids),
                needed=top_n - len(filtered_pids),
            )
            filtered_pids.extend(top_up)

        final_pids = filtered_pids[:top_n]
        recommendations: list[dict[str, Any]] = []
        for rank, pid in enumerate(final_pids, start=1):
            info = active_set.get(pid, {})
            recommendations.append(
                {
                    "rank": rank,
                    "product_id": pid,
                    "product_name": info.get("product_name"),
                    "category": info.get("category"),
                    "price": info.get("price"),
                    "image_url": info.get("image_url"),
                }
            )
        return recommendations

    # 4. Backward-compatible lookup when tenant has no catalog.csv
    product_lookup = None
    prod_path = f"data/processed/{tenant_id}/products.csv"
    if storage.exists(prod_path):
        try:
            p_content = storage.read_file(prod_path)
            pdf = pd.read_csv(io.BytesIO(p_content))
            id_col = "product_id" if "product_id" in pdf.columns else (
                "item_id" if "item_id" in pdf.columns else pdf.columns[0]
            )
            pdf[id_col] = pdf[id_col].astype(str)
            product_lookup = pdf.set_index(id_col)
        except Exception:
            pass

    top_product_ids = candidate_pids[:top_n]
    recommendations = []
    for rank, pid in enumerate(top_product_ids, start=1):
        p_name = None
        category = None
        if product_lookup is not None and pid in product_lookup.index:
            row = product_lookup.loc[pid]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[0]
            for name_field in ("product_name", "title", "Description", "name"):
                if name_field in row and pd.notna(row[name_field]):
                    p_name = str(row[name_field])
                    break
            for cat_field in ("category", "genres", "type"):
                if cat_field in row and pd.notna(row[cat_field]):
                    category = str(row[cat_field])
                    break

        recommendations.append(
            {
                "rank": rank,
                "product_id": pid,
                "product_name": p_name,
                "category": category,
            }
        )

    return recommendations


def _recommend_for_customer(
    tenant_id: str, customer_id: str, top_n: int, storage: StorageBackend | None = None
) -> tuple[list[dict[str, Any]], bool, str | None]:
    if storage is None:
        config = load_config()
        storage = get_storage_backend(config)

    active_set = get_active_catalog(tenant_id, storage=storage)

    if not personalization_allowed(tenant_id):
        return _get_fallback_recommendations(tenant_id, top_n, storage=storage, active_set=active_set), True, "package_inactive"

    # Fallback path for untrained tenants: do not error, return most-frequently-interacted-with products
    if not is_tenant_trained(tenant_id, storage=storage):
        return _get_fallback_recommendations(tenant_id, top_n, storage=storage, active_set=active_set), True, "model_not_trained"

    try:
        customers, products = _get_model_tables(tenant_id, storage=storage)
    except Exception as exc:
        logger.warning("Could not load model tables for tenant '%s' (%s). Falling back.", tenant_id, exc)
        return _get_fallback_recommendations(tenant_id, top_n, storage=storage, active_set=active_set), True, "model_not_trained"

    customer_ids = (
        set(customers["customer_id"].astype(str))
        if (customers is not None and "customer_id" in customers.columns)
        else set()
    )

    if str(customer_id) not in customer_ids:
        return _get_fallback_recommendations(tenant_id, top_n, storage=storage, active_set=active_set), True, "unknown_customer"

    customer_lookup = customers.set_index("customer_id")
    customer_row = (
        customer_lookup.loc[customer_id]
        if customer_id in customer_lookup.index
        else None
    )

    model = get_model_for_tenant(tenant_id, storage=storage)
    # Over-fetch candidates if active_set is active
    candidate_k = min(100, max(top_n * 3, 10)) if active_set is not None else top_n
    try:
        recommended_ids = model.recommend(customer_id, top_k=candidate_k)
    except TypeError:
        try:
            recommended_ids = model.recommend(customer_id, customer_row, top_k=candidate_k)
        except TypeError:
            recommended_ids = model.recommend(customer_row, top_k=candidate_k)

    if not recommended_ids:
        return _get_fallback_recommendations(tenant_id, top_n, storage=storage, active_set=active_set), True, "no_history"

    if active_set is not None:
        # Filter candidates to active catalogue products only
        filtered_ids = [str(pid).strip() for pid in recommended_ids if str(pid).strip() in active_set]
        if len(filtered_ids) < top_n:
            fallback_items = _get_fallback_recommendations(
                tenant_id, top_n=top_n, storage=storage, active_set=active_set
            )
            for it in fallback_items:
                f_pid = str(it["product_id"]).strip()
                if f_pid not in filtered_ids:
                    filtered_ids.append(f_pid)
                if len(filtered_ids) >= top_n:
                    break

        final_ids = filtered_ids[:top_n]
        recommendations = []
        for rank, pid in enumerate(final_ids, start=1):
            info = active_set.get(pid, {})
            recommendations.append(
                {
                    "rank": rank,
                    "product_id": pid,
                    "product_name": info.get("product_name"),
                    "category": info.get("category"),
                    "price": info.get("price"),
                    "image_url": info.get("image_url"),
                }
            )
        return recommendations, False, None

    # Backward-compatible branch without catalog.csv
    product_lookup = products.set_index("product_id")
    recommendations = []

    for rank, product_id in enumerate(recommended_ids[:top_n], start=1):
        product_row = (
            product_lookup.loc[product_id]
            if product_id in product_lookup.index
            else None
        )
        recommendations.append(
            {
                "rank": rank,
                "product_id": product_id,
                "product_name": (
                    None if product_row is None else product_row["product_name"]
                ),
                "category": (
                    None if product_row is None else product_row.get("category")
                ),
            }
        )

    return recommendations, False, None


def _log_recommendation_request(request: Request, tenant_id: str, is_fallback: bool) -> None:
    api_key = request.headers.get("x-api-key") or request.headers.get("X-API-Key")
    key_rec = get_key_record(api_key) if api_key else None
    key_type = (
        key_rec.get("key_type")
        if key_rec and key_rec.get("key_type")
        else ("public" if str(api_key or "").startswith("pk-") else "private" if str(api_key or "").startswith("sk-") else "unknown")
    )
    origin = request.headers.get("origin") or "none"
    model_or_fallback = "fallback" if is_fallback else "model"
    logger.info(
        "Recommendation request: tenant=%s, key_type=%s, origin=%s, result=%s",
        tenant_id,
        key_type,
        origin,
        model_or_fallback,
    )


def _handle_recommendation(
    tenant_id: str,
    customer_id: str,
    top_n: int,
    request: Request | None = None,
) -> dict[str, Any]:
    """Execute recommendation scoring, log request, and record telemetry."""
    if not customer_id or not customer_id.strip():
        raise HTTPException(status_code=400, detail="customer_id cannot be blank")

    clean_cid = customer_id.strip()
    start_t = time.perf_counter()
    recs, is_fallback, reason = _recommend_for_customer(tenant_id, clean_cid, top_n)
    active_set = get_active_catalog(tenant_id)
    if active_set:
        for item in recs:
            catalog_item = active_set.get(str(item["product_id"]), {})
            if catalog_item.get("product_url"):
                item["product_url"] = catalog_item["product_url"]
            offer = active_offer(catalog_item)
            if offer:
                item["offer"] = offer
    latency_ms = (time.perf_counter() - start_t) * 1000.0

    source = "live"
    if request is not None:
        _log_recommendation_request(request, tenant_id, is_fallback)
        header_src = request.headers.get("x-aipod-source") or request.headers.get("X-AIPOD-Source")
        if header_src == "wizard-test":
            source = "test"

    recommended_pids = [
        r["product_id"] if isinstance(r, dict) else getattr(r, "product_id", str(r))
        for r in recs
    ]
    rec_id = secrets.token_hex(8)
    record_recommendation(
        tenant_id=tenant_id,
        customer_id=clean_cid,
        top_n=top_n,
        fallback=is_fallback,
        reason=reason,
        latency_ms=latency_ms,
        source=source,
        recommended_products=recommended_pids,
        rec_id=rec_id,
    )

    return {
        "tenant_id": tenant_id,
        "customer_id": clean_cid,
        "recommendations": recs,
        "fallback": is_fallback,
        "reason": reason,
        "rec_id": rec_id,
    }


@router.get(
    "",
    response_model=RecommendationsResponse,
    summary="Get customer recommendations",
    description="Retrieve personalized top-N product recommendations for a customer. The tenant is resolved from the X-API-Key header.",
)
def get_recommendations(
    customer_id: str = Query(..., description="Customer ID to score"),
    top_n: int = Query(5, ge=1, le=50, description="Number of recommendations to return (1-50)"),
    request: Request = None,
    tenant_id: str = Depends(get_current_tenant),
) -> dict[str, Any]:
    """Retrieve personalized product recommendations for a customer."""
    return _handle_recommendation(tenant_id, customer_id, top_n, request)


@router.post(
    "",
    response_model=RecommendationsResponse,
    summary="Create customer recommendations",
    description="Retrieve personalized top-N product recommendations for a customer using a JSON request payload.",
)
def create_recommendations(
    payload: RecommendationRequest,
    request: Request = None,
    tenant_id: str = Depends(get_current_tenant),
) -> dict[str, Any]:
    """Retrieve recommendations using a JSON request body."""
    return _handle_recommendation(tenant_id, payload.customer_id, payload.top_n, request)


@router.get(
    "/offers",
    response_model=RecommendationsResponse,
    summary="Get personalized active offers",
    description="Rank currently valid catalog promotions using the customer's recommendation profile.",
)
def get_personalized_offers(
    customer_id: str = Query(..., description="Customer ID used for personalized ranking"),
    top_n: int = Query(5, ge=1, le=20),
    request: Request = None,
    tenant_id: str = Depends(get_current_tenant),
) -> dict[str, Any]:
    clean_cid = customer_id.strip()
    if not clean_cid:
        raise HTTPException(status_code=400, detail="customer_id cannot be blank")
    start_t = time.perf_counter()
    active_set = get_active_catalog(tenant_id) or {}
    if active_set:
        candidates, fallback, reason = _recommend_for_customer(tenant_id, clean_cid, 100)
        storage = get_storage_backend()
        signals = customer_offer_signals(tenant_id, clean_cid, storage)
        offers = rank_offers(active_set, candidates, top_n, customer_signals=signals)
    else:
        offers, fallback, reason = [], True, "no_catalog"
    rec_id = secrets.token_hex(8)
    source = "test" if request and request.headers.get("x-aipod-source") == "wizard-test" else "live"
    record_recommendation(
        tenant_id=tenant_id, customer_id=clean_cid, top_n=top_n,
        fallback=fallback, reason=reason,
        latency_ms=(time.perf_counter() - start_t) * 1000,
        source=source, recommended_products=[item["product_id"] for item in offers],
        kind="offer", rec_id=rec_id,
    )
    return {"tenant_id": tenant_id, "customer_id": clean_cid,
            "recommendations": offers, "fallback": fallback, "reason": reason,
            "rec_id": rec_id}


@router.get(
    "/sample-customers",
    response_model=SampleCustomersResponse,
    summary="Get sample customer IDs for tenant",
    description="Retrieve real sample customer IDs from processed data for testing recommendations.",
)
def get_sample_customers(
    limit: int = Query(10, ge=1, le=100, description="Max number of sample customer IDs to return"),
    request: Request = None,
    tenant_id: str = Depends(get_current_tenant),
) -> dict[str, Any]:
    """Retrieve sample customer IDs from processed customers.csv without reading the whole file."""
    config = load_config()
    storage = get_storage_backend(config)
    proc_path = f"data/processed/{tenant_id}/customers.csv"
    if not storage.exists(proc_path) and tenant_id == "telco_default":
        if storage.exists("data/processed/customers.csv"):
            proc_path = "data/processed/customers.csv"

    if not storage.exists(proc_path):
        return {"tenant_id": tenant_id, "customer_ids": []}

    try:
        # Read up to 32 KB through storage.read_file_range to avoid loading full file
        chunk = storage.read_file_range(proc_path, start=0, length=32768)
        if not chunk:
            return {"tenant_id": tenant_id, "customer_ids": []}

        text = chunk.decode("utf-8", errors="replace")

        # If chunk hit the 32 KB buffer limit, drop the last (possibly truncated) line
        if len(chunk) >= 32768:
            last_nl = max(text.rfind("\n"), text.rfind("\r"))
            if last_nl > 0:
                text = text[:last_nl]

        # Parse with standard csv.reader to correctly handle quoted fields and delimiters
        reader = csv.reader(io.StringIO(text))
        try:
            header = next(reader)
        except StopIteration:
            return {"tenant_id": tenant_id, "customer_ids": []}

        if not header:
            return {"tenant_id": tenant_id, "customer_ids": []}

        norm_header = [h.strip() for h in header]
        col_idx = 0
        for candidate in ("customer_id", "customerID", "customer", "id"):
            if candidate in norm_header:
                col_idx = norm_header.index(candidate)
                break

        sample_ids: list[str] = []
        seen: set[str] = set()
        for row in reader:
            if len(row) > col_idx:
                cid = row[col_idx].strip()
                if cid and cid not in seen:
                    seen.add(cid)
                    sample_ids.append(cid)
                    if len(sample_ids) >= limit:
                        break

        return {"tenant_id": tenant_id, "customer_ids": sample_ids}
    except Exception as exc:
        logger.warning("[%s] Failed to extract sample customers from %s: %s", tenant_id, proc_path, exc)

    return {"tenant_id": tenant_id, "customer_ids": []}


@router.get(
    "/similar/{product_id}",
    response_model=SimilarProductsResponse,
    summary="Get similar products",
    description=(
        "Retrieve similar products based on category, brand, price, specifications, "
        "and text similarity. Public (pk-) and private (sk-) API keys permitted."
    ),
)
def get_similar_products(
    product_id: str,
    top_n: int = Query(4, ge=1, le=20, description="Number of similar products to return (1-20)"),
    same_category: bool = Query(True, description="Restrict similar products to same category"),
    max_price_ratio: float = Query(2.0, ge=0.0, description="Filter candidates by price ratio (0 to disable)"),
    demo_catalog: str | None = Query(None, description="Use the Telco demo catalog only when this account has no matching products"),
    request: Request = None,
    tenant_id: str = Depends(get_current_tenant),
) -> dict[str, Any]:
    """Retrieve similar products for a target product ID."""
    clean_pid = (product_id or "").strip()
    start_t = time.perf_counter()

    result = find_similar_products(
        tenant_id=tenant_id,
        product_id=clean_pid,
        top_n=top_n,
        same_category=same_category,
        max_price_ratio=max_price_ratio,
    )
    if demo_catalog not in (None, "telco"):
        raise HTTPException(status_code=400, detail="Unknown demo catalog")
    if demo_catalog == "telco" and not result.get("similar") and result.get("reason") == "unknown_product":
        # Keep the demo useful before a company uploads its own catalog. This
        # fixture runs through the same similarity engine under a separate
        # cache key and never writes to or reads another tenant's data.
        demo_tenant = f"__telco_demo__{tenant_id}"
        result = find_similar_products(
            tenant_id=demo_tenant,
            product_id=clean_pid,
            top_n=top_n,
            same_category=same_category,
            max_price_ratio=max_price_ratio,
            storage=TelcoDemoStorage(demo_tenant),
        )
        result["tenant_id"] = tenant_id
        result["catalog_source"] = "telco_sample"

    latency_ms = (time.perf_counter() - start_t) * 1000.0

    source = "live"
    if request is not None:
        header_src = request.headers.get("x-aipod-source") or request.headers.get("X-AIPOD-Source")
        if header_src == "wizard-test":
            source = "test"

    recommended_pids = [item["product_id"] for item in result.get("similar", [])]

    record_recommendation(
        tenant_id=tenant_id,
        customer_id=clean_pid,
        top_n=top_n,
        fallback=result.get("fallback", False),
        reason=result.get("reason"),
        latency_ms=latency_ms,
        source=source,
        recommended_products=recommended_pids,
        kind="similar",
        target_product_id=clean_pid,
        rec_id=result.get("rec_id"),
    )

    return result


@router.get(
    "/{customer_id}",
    response_model=RecommendationsResponse,
    summary="Get recommendations by customer ID path",
    description="Retrieve personalized top-N product recommendations for a specific customer ID passed in the URL path.",
)
def get_recommendations_for_customer(
    customer_id: str,
    request: Request = None,
    top_n: int = Query(5, ge=1, le=50, description="Number of recommendations to return (1-50)"),
    tenant_id: str = Depends(get_current_tenant),
) -> dict[str, Any]:
    """Retrieve personalized product recommendations for a customer specified by path."""
    return _handle_recommendation(tenant_id, customer_id, top_n, request)
