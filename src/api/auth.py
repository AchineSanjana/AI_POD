"""API Key authentication dependency and tenant lookup for FastAPI endpoints.

Reads tenant authentication records from configuration/SSM and resolves incoming
API keys to their respective tenant IDs. Supports 'private' and 'public' key types,
restricting public keys server-side to tracking, recommendations, and public products.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import Header, HTTPException, Request

from src.utils.config import get_tenant_auth_records, load_config

# In-memory mapping of api_key -> tenant_id loaded from config
TENANT_AUTH_MAPPING: dict[str, str] = {}

# In-memory mapping of api_key -> key record dict
TENANT_KEY_RECORDS: dict[str, dict[str, Any]] = {}

# Endpoints and HTTP methods permitted for public API keys (exact match)
PUBLIC_KEY_ALLOWED_ACTIONS: set[tuple[str, str]] = {
    ("POST", "/v1/track"),
    ("POST", "/track"),
    ("GET", "/v1/recommendations"),
    ("GET", "/recommendations"),
    ("GET", "/v1/catalog/public"),
}

# Path prefixes also permitted for public API keys (covers /{customer_id} and /similar/{product_id} variants)
PUBLIC_KEY_ALLOWED_PREFIXES: list[tuple[str, str]] = [
    ("GET", "/v1/recommendations/"),
    ("GET", "/recommendations/"),
]


def is_real_tenant(tenant_id: str) -> bool:
    """Check if a tenant is a real / production-like tenant vs throwaway test tenant.

    Tenants starting with test prefixes ('e2e_', 'test_', 'tenant_', 'bench_', 'mock_', 'tmp_')
    are test-scoped. System tenants like 'telco_default', 'fixture_ecommerce', 'movielens_demo'
    and customer-onboarded tenants are real tenants.
    """
    t = str(tenant_id).strip().lower()
    test_prefixes = ("e2e_", "test_", "tenant_", "bench_", "mock_", "tmp_")
    if any(t.startswith(prefix) for prefix in test_prefixes):
        return False
    return True


def require_package_for_account_key(tenant_id: str, *, known_account: bool = False) -> None:
    """Reject issued account keys when their Paddle package is inactive."""
    if os.environ.get("BILLING_PACKAGE_FIRST_KEYS", "").lower() not in {"1", "true", "yes"}:
        return
    from src.accounts.storage import get_account_by_tenant_id
    if tenant_id == "admin" or (not known_account and get_account_by_tenant_id(tenant_id) is None):
        return  # Built-in demo/system tenants have no company billing account.
    from src.monetization.access import paid_plan_allowed
    if not paid_plan_allowed(tenant_id):
        raise HTTPException(status_code=403, detail="A selected, active Paddle plan is required for API access")


def require_package_for_training(tenant_id: str) -> None:
    """Prevent account-owned training until Paddle confirms a usable plan."""
    if os.environ.get("BILLING_PACKAGE_FIRST_KEYS", "").lower() not in {"1", "true", "yes"}:
        return
    from src.accounts.storage import get_account_by_tenant_id
    if tenant_id == "admin" or get_account_by_tenant_id(tenant_id) is None:
        return
    from src.monetization.access import paid_plan_allowed
    if not paid_plan_allowed(tenant_id, refresh=True):
        raise HTTPException(status_code=403, detail="Choose a Paddle plan before training a dataset")


def is_request_allowed_for_key(key_type: str, method: str, path: str) -> bool:
    """Check whether an HTTP request (method + path) is permitted for a given key type.

    - Private keys: Permitted everywhere across the entire API.
    - Public keys: Permitted for tracking, recommendations, and the public product list.
    """
    clean_type = str(key_type).strip().lower()
    if clean_type == "private":
        return True

    if clean_type == "public":
        norm_method = method.upper()
        norm_path = path.rstrip("/")
        if not norm_path:
            norm_path = "/"
        # Exact match
        if (norm_method, norm_path) in PUBLIC_KEY_ALLOWED_ACTIONS:
            return True
        # Prefix match for /{customer_id} variants
        for allowed_method, allowed_prefix in PUBLIC_KEY_ALLOWED_PREFIXES:
            if norm_method == allowed_method and path.startswith(allowed_prefix):
                return True
        return False

    return False


def load_tenant_auth(config: dict[str, Any] | None = None) -> dict[str, str]:
    """Load tenants_auth records and mapping into in-memory lookup structures."""
    if config is None:
        try:
            config = load_config()
        except Exception:
            config = {}

    records = get_tenant_auth_records(config)
    TENANT_KEY_RECORDS.clear()
    TENANT_KEY_RECORDS.update(records)

    mapping = {k: rec["tenant_id"] for k, rec in records.items()}
    TENANT_AUTH_MAPPING.clear()
    TENANT_AUTH_MAPPING.update(mapping)
    return TENANT_AUTH_MAPPING


# Auto-load on import
load_tenant_auth()


def get_key_record(api_key: str | None) -> dict[str, Any] | None:
    """Retrieve full key record for an API key.

    Returns dict containing 'tenant_id', 'key_type', and 'created_at', or None if invalid.
    """
    if not api_key:
        return None

    # CRITICAL SECURITY: Never allow mock/test wildcard keys in production environments
    is_prod = os.environ.get("ENV", "").lower() in (
        "production",
        "prod",
    ) or os.environ.get("AI_POD_ENV", "").lower() in ("production", "prod")
    if is_prod and api_key.endswith("-xxxx"):
        return None

    if api_key in TENANT_KEY_RECORDS:
        return TENANT_KEY_RECORDS[api_key]

    if api_key in TENANT_AUTH_MAPPING:
        t = TENANT_AUTH_MAPPING[api_key]
        key_type = "public" if api_key.startswith("pk-") else "private"
        rec = {"tenant_id": t, "key_type": key_type, "created_at": None}
        TENANT_KEY_RECORDS[api_key] = rec
        return rec

    # If not found in memory, reload from storage/config
    load_tenant_auth()

    if api_key in TENANT_KEY_RECORDS:
        return TENANT_KEY_RECORDS[api_key]

    if api_key in TENANT_AUTH_MAPPING:
        t = TENANT_AUTH_MAPPING[api_key]
        key_type = "public" if api_key.startswith("pk-") else "private"
        rec = {"tenant_id": t, "key_type": key_type, "created_at": None}
        TENANT_KEY_RECORDS[api_key] = rec
        return rec

    # Auto-generation fallback for demo/test tenants in config['tenants'] or discoverable tenants
    # CRITICAL SECURITY: Never allow mock/test wildcard keys in production environments
    is_prod = os.environ.get("ENV", "").lower() in (
        "production",
        "prod",
    ) or os.environ.get("AI_POD_ENV", "").lower() in ("production", "prod")
    if is_prod:
        return None

    try:
        cfg = load_config()
        tenants = (
            set(cfg.get("tenants", {}).keys())
            if isinstance(cfg.get("tenants"), dict)
            else set()
        )
        tenants.update(
            [
                "admin",
                "telco_default",
                "fresh_cart_co",
                "thread_co",
                "online_retail",
                "movielens_demo",
                "movielens_small",
                "fixture_ecommerce",
            ]
        )
        if api_key in ("sk-ecommerce-xxxx", "pk-ecommerce-xxxx"):
            k_type = "public" if api_key.startswith("pk-") else "private"
            rec = {
                "tenant_id": "fixture_ecommerce",
                "key_type": k_type,
                "created_at": None,
            }
            TENANT_KEY_RECORDS[api_key] = rec
            TENANT_AUTH_MAPPING[api_key] = "fixture_ecommerce"
            return rec

        if api_key in ("sk-movielens-xxxx", "pk-movielens-xxxx"):
            k_type = "public" if api_key.startswith("pk-") else "private"
            rec = {
                "tenant_id": "movielens_demo",
                "key_type": k_type,
                "created_at": None,
            }
            TENANT_KEY_RECORDS[api_key] = rec
            TENANT_AUTH_MAPPING[api_key] = "movielens_demo"
            return rec

        for t in tenants:
            if api_key == f"sk-{t}-xxxx":
                rec = {"tenant_id": t, "key_type": "private", "created_at": None}
                TENANT_KEY_RECORDS[api_key] = rec
                TENANT_AUTH_MAPPING[api_key] = t
                return rec
            if api_key == f"pk-{t}-xxxx":
                rec = {"tenant_id": t, "key_type": "public", "created_at": None}
                TENANT_KEY_RECORDS[api_key] = rec
                TENANT_AUTH_MAPPING[api_key] = t
                return rec

        # Generic pattern check: pk-<tenant_id>-xxxx or sk-<tenant_id>-xxxx (supports both hyphens and underscores)
        if (
            api_key.startswith("pk-") or api_key.startswith("sk-")
        ) and api_key.endswith("-xxxx"):
            raw_t = api_key[3:-5]
            t = raw_t.replace("-", "_")
            if raw_t in tenants or t in tenants or (raw_t == "telco" or t == "telco"):
                resolved_tenant = (
                    "telco_default"
                    if (raw_t == "telco" or t == "telco")
                    else (raw_t if raw_t in tenants else t)
                )
                k_type = "public" if api_key.startswith("pk-") else "private"
                rec = {
                    "tenant_id": resolved_tenant,
                    "key_type": k_type,
                    "created_at": None,
                }
                TENANT_KEY_RECORDS[api_key] = rec
                TENANT_AUTH_MAPPING[api_key] = resolved_tenant
                return rec
    except Exception:
        pass

    # Backward compatibility: manually injected keys in TENANT_AUTH_MAPPING
    if api_key in TENANT_AUTH_MAPPING:
        t = TENANT_AUTH_MAPPING[api_key]
        key_type = "public" if api_key.startswith("pk-") else "private"
        rec = {"tenant_id": t, "key_type": key_type, "created_at": None}
        TENANT_KEY_RECORDS[api_key] = rec
        return rec

    return None


def get_current_tenant(
    request: Request = None,  # type: ignore[assignment]
    x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> str:
    """FastAPI dependency to authenticate requests, enforce key type restrictions, and resolve tenant_id.

    Reads API key from the X-API-Key header.
    - If missing or invalid, raises 401 Unauthorized.
    - If key_type is 'public' and requested action is not allowed, raises 403 Forbidden.
    - Otherwise returns the authenticated tenant_id.
    """
    if not x_api_key:
        raise HTTPException(
            status_code=401,
            detail="API key is missing. Provide a valid 'X-API-Key' header.",
        )

    record = get_key_record(x_api_key)
    if not record:
        raise HTTPException(
            status_code=401,
            detail=f"Invalid API Key: '{x_api_key}'",
        )

    # Server-side restriction check for public keys
    if record.get("key_type") == "public" and request is not None:
        if not is_request_allowed_for_key("public", request.method, request.url.path):
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Forbidden: Public API keys are only permitted for POST /v1/track and "
                    f"GET /v1/recommendations. Action '{request.method} {request.url.path}' is not allowed."
                ),
            )

    # Prevent demo alias keys (*-xxxx) from calling catalogue write endpoints for real tenants
    if x_api_key.strip().endswith("-xxxx") and request is not None:
        norm_method = (request.method or "").upper()
        norm_path = request.url.path or ""
        if norm_method in ("POST", "PATCH", "DELETE") and (
            norm_path.startswith("/v1/catalog") or norm_path.startswith("/catalog")
        ):
            if is_real_tenant(record["tenant_id"]):
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"Forbidden: Demo alias key '{x_api_key.strip()}' cannot perform catalogue write "
                        f"operations ({norm_method} {norm_path}) for real tenant '{record['tenant_id']}'. "
                        "Use a real private API key or session token."
                    ),
                )

    require_package_for_account_key(record["tenant_id"])
    return record["tenant_id"]


def get_public_key_tenant(
    x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> str:
    """FastAPI dependency to authenticate requests with a public key ONLY.

    - If missing or invalid: raises 401 Unauthorized.
    - If key_type is not 'public' (e.g. private key): raises 403 Forbidden.
    - Otherwise returns the authenticated tenant_id.
    """
    if not x_api_key:
        raise HTTPException(
            status_code=401,
            detail="API key is missing. Provide a valid 'X-API-Key' header.",
        )

    record = get_key_record(x_api_key)
    if not record:
        raise HTTPException(
            status_code=401,
            detail=f"Invalid API Key: '{x_api_key}'",
        )

    if record.get("key_type") != "public":
        raise HTTPException(
            status_code=403,
            detail="Forbidden: This endpoint is authenticated by a public API key only.",
        )

    require_package_for_account_key(record["tenant_id"])
    return record["tenant_id"]


def get_tenant_for_admin_action(
    request: Request = None,  # type: ignore[assignment]
    x_api_key: str | None = Header(None, alias="X-API-Key"),
    authorization: str | None = Header(None, alias="Authorization"),
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
) -> str:
    """FastAPI dependency for administrative and onboarding actions.

    Accepts EITHER:
    1. A private 'sk-' X-API-Key (public 'pk-' keys are strictly forbidden with 403).
    2. A valid session JWT (via Authorization: Bearer <token> or X-Session-Token).
       Rejects MFA challenge tickets with 401. If ENFORCE_EMAIL_VERIFICATION is enabled,
       unverified accounts receive 403 Forbidden.

    In all cases, tenant_id is derived strictly from the authenticated credentials,
    never from request parameters.
    """
    # 1. Inspect X-API-Key if provided
    if x_api_key and x_api_key.strip():
        clean_key = x_api_key.strip()
        record = get_key_record(clean_key)
        if not record:
            raise HTTPException(
                status_code=401,
                detail=f"Invalid API Key: '{clean_key}'",
            )
        if record.get("key_type") == "public" or clean_key.startswith("pk-"):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Forbidden: Public API keys (pk-...) cannot perform administrative or "
                    "onboarding actions. Use a private API key (sk-...) or session token."
                ),
            )

        resolved_tenant = record["tenant_id"]

        # Prevent demo alias keys (*-xxxx) from calling catalogue write endpoints for real tenants
        if clean_key.endswith("-xxxx") and request is not None:
            norm_method = (request.method or "").upper()
            norm_path = request.url.path or ""
            if norm_method in ("POST", "PATCH", "DELETE") and (
                norm_path.startswith("/v1/catalog") or norm_path.startswith("/catalog")
            ):
                if is_real_tenant(resolved_tenant):
                    raise HTTPException(
                        status_code=403,
                        detail=(
                            f"Forbidden: Demo alias key '{clean_key}' cannot perform catalogue write "
                            f"operations ({norm_method} {norm_path}) for real tenant '{resolved_tenant}'. "
                            "Use a real private API key or session token."
                        ),
                    )

        require_package_for_account_key(resolved_tenant)
        return resolved_tenant

    # 2. Inspect session JWT (Authorization: Bearer <token> or X-Session-Token)
    token: str | None = None
    if authorization:
        parts = authorization.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]
        elif len(parts) == 1:
            token = parts[0]
    if not token and x_session_token:
        token = x_session_token.strip()

    if token:
        from src.accounts.session import verify_session_token
        from src.accounts.storage import get_account_by_id

        payload = verify_session_token(token)
        account_id = payload.get("account_id") or payload.get("sub")
        if not account_id:
            raise HTTPException(
                status_code=401,
                detail="Malformed session token payload",
            )

        account_record = get_account_by_id(account_id)
        if not account_record:
            raise HTTPException(
                status_code=401,
                detail="Account not found or inactive",
            )

        # Enforce email verification if configured
        enforce_email = os.environ.get(
            "ENFORCE_EMAIL_VERIFICATION", "false"
        ).strip().lower() in ("true", "1", "yes")
        if enforce_email and not account_record.get("email_verified", False):
            raise HTTPException(
                status_code=403,
                detail="Email has not been verified. Please verify your email before performing this action.",
            )

        tenant_id = account_record.get("tenant_id")
        if not tenant_id:
            raise HTTPException(
                status_code=401,
                detail="Account is not associated with any tenant",
            )
        require_package_for_account_key(str(tenant_id), known_account=True)
        return str(tenant_id)

    # 3. Neither X-API-Key nor session token provided
    raise HTTPException(
        status_code=401,
        detail=(
            "Authentication required. Provide a private 'X-API-Key' (sk-...) or "
            "'Authorization: Bearer <session_token>'."
        ),
    )
