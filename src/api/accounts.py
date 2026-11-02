"""Company Accounts API endpoints.

Provides:
- POST /v1/accounts/signup: Register a company account, hash password with bcrypt,
  and generate a unique tenant_id.
- POST /v1/accounts/login: Authenticate company account and issue session JWT.
- GET /v1/accounts/me: Retrieve public account profile (authenticated by session token).
- POST /v1/accounts/keys/regenerate: Invalidate existing keys and issue fresh pair.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from src.accounts.service import (
    AccountError,
    AuthenticationFailedError,
    DuplicateEmailError,
    InvalidCompanyNameError,
    InvalidEmailError,
    WeakPasswordError,
    get_account_me_profile,
    login_company_account,
    regenerate_account_keys,
    signup_company_account,
    package_key_gating_enabled,
    account_businesses,
    create_business,
    require_owned_business,
)
from src.accounts.session import get_current_account
from src.accounts.storage import get_account_by_id
from src.monetization.access import personalization_allowed
from src.monetization.entitlements import (
    get_entitlement, activate_trial_entitlement, create_paddle_checkout,
    create_paddle_portal_session, get_paddle_catalog, submit_enterprise_request,
    get_enterprise_request, create_enterprise_checkout,
)
from src.utils.key_manager import get_tenant_public_key, issue_tenant_keys, issue_business_key, list_business_keys, revoke_business_key
from src.api.rate_limiter import check_ip_rate_limit

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/accounts",
    tags=["accounts"],
)


@router.get("/billing/usage", summary="View this company's observed billing usage")
def get_billing_usage(
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    """Return only the authenticated account's tenant snapshot."""
    snapshot = get_entitlement(current_account["tenant_id"])
    if snapshot is None:
        raise HTTPException(status_code=503, detail="Billing usage is unavailable")
    return snapshot


class AccountSignupRequest(BaseModel):
    """Payload for company account registration."""

    company_name: str = Field(..., description="Display or trading name of the company")
    email: str = Field(..., description="Developer / company contact email")
    password: str = Field(..., description="Password (at least 8 characters)")


class AccountSignupResponse(BaseModel):
    """Public representation of a created company account.

    Never contains password or password hash.
    In package mode, keys are absent until trial or paid-package activation.

    CRITICAL SECURITY NOTICE:
    The private key is disclosed in plaintext once when it is issued.
    It will never be displayed or retrievable in plaintext again through a
    customer API endpoint. The frontend UI must present this
    key to the user with a prompt to copy and securely save it immediately.
    """

    account_id: str = Field(..., description="Unique account ID (e.g. acc_8f2k1x)")
    tenant_id: str = Field(..., description="Provisioned tenant identifier")
    company_name: str = Field(..., description="Company name")
    email: str = Field(..., description="Contact email")
    created_at: str = Field(..., description="ISO-8601 creation timestamp")
    email_verified: bool = Field(False, description="Verification status of the email")
    private_key: str | None = Field(
        ...,
        description=(
            "Private API key (sk-...) when issued. Disclosed strictly once; "
            "not retrievable in plaintext again."
        ),
    )
    public_key: str | None = Field(
        ...,
        description="Public API key (pk-...) when issued for an activated package.",
    )
    note: str = Field(
        default=(
            "The private key is shown here once and will not be retrievable in "
            "plaintext again. Please store it securely."
        ),
        description="Security advisory regarding secret key disclosure",
    )
    warning: str = Field(
        default=(
            "The private key is shown here once and will not be retrievable in "
            "plaintext again. Please store it securely."
        ),
        description="Security advisory regarding secret key disclosure",
    )


class AccountLoginRequest(BaseModel):
    """Payload for company account login."""

    email: str = Field(..., description="Account email address")
    password: str = Field(..., description="Account password")


class AccountLoginResponse(BaseModel):
    """Session authentication token response."""

    access_token: str = Field(..., description="Short-lived JWT session token")
    session_token: str = Field(..., description="Short-lived JWT session token")
    token_type: str = Field(default="bearer", description="Token type")
    expires_in: int = Field(..., description="Token validity in seconds")
    account_id: str = Field(..., description="Account identifier")
    tenant_id: str = Field(..., description="Associated tenant identifier")


class AccountMeResponse(BaseModel):
    """Public account profile representation.

    CRITICAL SECURITY NOTICE:
    Returns company_name, tenant_id, and public_key ONLY.
    Never returns private_key or password.
    """

    company_name: str = Field(..., description="Display or trading name of the company")
    tenant_id: str = Field(..., description="Associated tenant identifier")
    public_key: str | None = Field(
        ...,
        description="Public API key (pk-...). Permitted for client-side SDK tracking.",
    )
    businesses: list[dict[str, str]] = Field(default_factory=list)


class BusinessCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


class KeyCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=80)
    key_type: str = Field(..., pattern="^(public|private)$")


@router.get("/businesses", summary="List isolated business workspaces")
def list_businesses(current_account: dict[str, Any] = Depends(get_current_account)) -> dict[str, Any]:
    record = get_account_by_id(current_account["account_id"])
    if not record:
        raise HTTPException(status_code=404, detail="Account not found")
    return {"businesses": [{**b, "public_key": get_tenant_public_key(b["tenant_id"])}
                           for b in account_businesses(record)],
            "billing_account_id": record["tenant_id"]}


@router.post("/businesses", status_code=201, summary="Create an isolated business workspace")
def add_business(payload: BusinessCreateRequest,
                 current_account: dict[str, Any] = Depends(get_current_account)) -> dict[str, str]:
    try:
        return create_business(current_account["account_id"], payload.name)
    except (AccountError, InvalidCompanyNameError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Could not provision business workspace: %s", exc)
        raise HTTPException(status_code=503, detail="Business provisioning is unavailable") from exc


@router.get("/businesses/{tenant_id}/keys", summary="List key metadata for one business")
def business_keys(tenant_id: str,
                  current_account: dict[str, Any] = Depends(get_current_account)) -> dict[str, Any]:
    try:
        require_owned_business(current_account["account_id"], tenant_id)
    except AccountError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"tenant_id": tenant_id, "keys": list_business_keys(tenant_id)}


@router.post("/businesses/{tenant_id}/keys", status_code=201,
             summary="Issue one named key for an owned business")
def add_business_key(tenant_id: str, payload: KeyCreateRequest,
                     current_account: dict[str, Any] = Depends(get_current_account)) -> dict[str, Any]:
    try:
        require_owned_business(current_account["account_id"], tenant_id)
    except AccountError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if package_key_gating_enabled() and not personalization_allowed(tenant_id):
        raise HTTPException(status_code=403, detail="Activate an account package before creating keys")
    try:
        return issue_business_key(tenant_id, payload.key_type, payload.label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/businesses/{tenant_id}/keys/{key_id}", status_code=204,
               summary="Revoke one key without affecting other keys")
def remove_business_key(tenant_id: str, key_id: str,
                        current_account: dict[str, Any] = Depends(get_current_account)) -> None:
    try:
        require_owned_business(current_account["account_id"], tenant_id)
        revoke_business_key(tenant_id, key_id)
    except (AccountError, KeyError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class AccountKeysRegenerateResponse(BaseModel):
    """Key regeneration response containing new credentials.

    CRITICAL SECURITY NOTICE:
    Returns newly generated private and public key pair. The old pair is
    invalidated immediately. The private key is disclosed strictly once.
    """

    account_id: str = Field(..., description="Account identifier")
    tenant_id: str = Field(..., description="Tenant identifier")
    private_key: str = Field(
        ...,
        description=(
            "Newly generated private API key (sk-...). Disclosed strictly once."
        ),
    )
    public_key: str = Field(
        ...,
        description="Newly generated public API key (pk-...).",
    )
    note: str = Field(
        default=(
            "The private key is shown here once and will not be retrievable in "
            "plaintext again. Please store it securely."
        ),
        description="Security advisory regarding secret key disclosure",
    )
    warning: str = Field(
        default=(
            "The private key is shown here once and will not be retrievable in "
            "plaintext again. Please store it securely."
        ),
        description="Security advisory regarding secret key disclosure",
    )


class TrialActivationRequest(BaseModel):
    package_preference: str = Field(..., description="starter or growth evaluation preference")


class PaddleCheckoutRequest(BaseModel):
    plan_code: str
    interval: str = "month"


class EnterpriseRequestBody(BaseModel):
    requirements: str = Field(min_length=10, max_length=3000)


class EnterpriseCheckoutBody(BaseModel):
    request_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


@router.post("/enterprise/request", summary="Request an Enterprise quote",
             dependencies=[Depends(check_ip_rate_limit(scope="enterprise_request", limit=5))])
def enterprise_request(
    payload: EnterpriseRequestBody,
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    try:
        return submit_enterprise_request(
            current_account["tenant_id"], current_account["company_name"],
            current_account["email"], payload.requirements,
        )
    except Exception as exc:
        logger.warning("Enterprise request failed for %s: %s", current_account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Enterprise request is unavailable") from exc


@router.get("/enterprise/quote", summary="Get this company's Enterprise quote")
def enterprise_quote(
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    try:
        return get_enterprise_request(current_account["tenant_id"])
    except Exception as exc:
        logger.warning("Enterprise quote lookup failed for %s: %s", current_account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Enterprise quote is unavailable") from exc


@router.post("/enterprise/checkout", summary="Prepare this company's approved Enterprise checkout",
             dependencies=[Depends(check_ip_rate_limit(scope="enterprise_checkout", limit=10))])
def enterprise_checkout(
    payload: EnterpriseCheckoutBody,
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    try:
        return create_enterprise_checkout(current_account["tenant_id"], payload.request_id)
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) == 409:
            raise HTTPException(status_code=409, detail="No purchasable Enterprise quote is available for this company") from exc
        logger.warning("Enterprise checkout failed for %s: %s", current_account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Enterprise checkout is unavailable") from exc


@router.post("/paddle/portal-session", summary="Open Paddle's customer portal for this account",
             dependencies=[Depends(check_ip_rate_limit(scope="paddle_portal", limit=10))])
def paddle_portal_session(
    response: Response,
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return {"url": create_paddle_portal_session(current_account["tenant_id"])}
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) == 409:
            raise HTTPException(
                status_code=409,
                detail="This company has no Paddle subscription. Complete checkout with this account first.",
            ) from exc
        logger.warning("Paddle portal unavailable for tenant %s: %s", current_account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle customer portal is unavailable") from exc


@router.get("/paddle/catalog", summary="Get Paddle sandbox prices for the company portal")
def paddle_catalog(
    request: Request,
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    del current_account
    try:
        catalog = get_paddle_catalog()
    except Exception as exc:
        logger.warning("Paddle catalog unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Paddle sandbox catalog is unavailable") from exc
    for header in ("cf-ipcountry", "x-vercel-ip-country", "cloudfront-viewer-country"):
        country = request.headers.get(header, "").upper()
        if re.fullmatch(r"[A-Z]{2}", country) and country not in {"XX", "T1"}:
            catalog["country_code"] = country
            break
    return catalog


@router.get("/paddle/client-config", summary="Get public Paddle.js sandbox configuration")
def paddle_client_config(response: Response) -> dict[str, str]:
    """The browser-safe token lets Paddle open a transaction payment link."""
    response.headers["Cache-Control"] = "no-store"
    try:
        catalog = get_paddle_catalog()
    except Exception as exc:
        logger.warning("Paddle client configuration unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle sandbox checkout is unavailable") from exc
    return {"environment": catalog["environment"], "client_token": catalog["client_token"]}


@router.post("/paddle/checkout", summary="Prepare Paddle sandbox checkout",
             dependencies=[Depends(check_ip_rate_limit(scope="paddle_checkout", limit=10))])
def paddle_checkout(
    payload: PaddleCheckoutRequest,
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    if not package_key_gating_enabled():
        raise HTTPException(status_code=503, detail="Package access is not configured")
    if payload.plan_code not in {"starter", "growth", "scale"} or payload.interval not in {"month", "year"}:
        raise HTTPException(status_code=400, detail="Choose a valid package and billing interval")
    try:
        return create_paddle_checkout(current_account["tenant_id"], payload.plan_code, payload.interval)
    except Exception as exc:
        logger.warning("Paddle checkout unavailable for tenant %s: %s", current_account["tenant_id"], exc)
        raise HTTPException(status_code=503, detail="Paddle sandbox checkout is unavailable") from exc


@router.post("/paddle/activate", summary="Issue keys after verified Paddle entitlement",
             dependencies=[Depends(check_ip_rate_limit(scope="paddle_activate", limit=20))])
def activate_paid_package(
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    tenant_id = current_account["tenant_id"]
    snapshot = get_entitlement(tenant_id, refresh=True)
    if (not snapshot or snapshot.get("stale") or snapshot.get("status") not in {"active", "trialing"}
            or snapshot.get("plan_code") not in {"starter", "growth", "scale", "enterprise"}):
        raise HTTPException(status_code=409, detail="Verified subscription has not arrived yet")
    if get_tenant_public_key(tenant_id):
        return {"status": snapshot["status"], "plan_code": snapshot["plan_code"], "keys_issued": False}
    try:
        keys = issue_tenant_keys(tenant_id)
    except Exception as exc:
        logger.warning("Could not issue paid package keys for tenant %s: %s", tenant_id, exc)
        raise HTTPException(status_code=503, detail="API keys are not available yet") from exc
    return {"status": snapshot["status"], "plan_code": snapshot["plan_code"], "keys_issued": True,
            "private_key": keys["sk"], "public_key": keys["pk"]}


@router.get("/trial/availability", summary="Check whether trial activation is configured")
def trial_availability(
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    configured = (
        package_key_gating_enabled()
        and bool(os.environ.get("BILLING_API_URL"))
        and len(os.environ.get("BILLING_INTERNAL_TOKEN", "")) >= 32
        and len(os.environ.get("BILLING_SIGNING_SECRET", "")) >= 32
    )
    verified = os.environ.get("AI_POD_ENV", "").lower() != "production" or bool(current_account.get("email_verified"))
    return {"available": configured and verified, "email_verification_required": configured and not verified}


@router.post("/trial/activate", summary="Activate one free trial and issue API keys")
def activate_trial(
    payload: TrialActivationRequest,
    current_account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    """Only a verified billing grant can unlock the first key pair."""
    if not package_key_gating_enabled():
        raise HTTPException(status_code=404, detail="Package activation is not enabled")
    if payload.package_preference not in {"starter", "growth"}:
        raise HTTPException(status_code=400, detail="Choose starter or growth")
    tenant_id = current_account["tenant_id"]
    if os.environ.get("AI_POD_ENV", "").lower() == "production" and not current_account.get("email_verified"):
        raise HTTPException(status_code=403, detail="Verify company email before activating a trial")
    if get_tenant_public_key(tenant_id):
        raise HTTPException(status_code=409, detail="API keys were already issued for this company")
    try:
        entitlement = activate_trial_entitlement(tenant_id, payload.package_preference)
    except Exception as exc:
        logger.warning("Trial activation failed for tenant %s: %s", tenant_id, exc)
        raise HTTPException(status_code=503, detail="Trial activation is unavailable") from exc
    keys = issue_tenant_keys(tenant_id)
    return {
        "tenant_id": tenant_id,
        "plan_code": entitlement["plan_code"],
        "trial_expires_at": entitlement["trial_expires_at"],
        "private_key": keys["sk"], "public_key": keys["pk"],
    }


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=AccountSignupResponse,
    dependencies=[Depends(check_ip_rate_limit(scope="signup"))],
    summary="Sign up a new company account",
    description=(
        "Registers a new company account, hashes password using bcrypt, "
        "assigns a unique tenant_id, and issues API keys only after package "
        "activation when package key gating is enabled."
    ),
)
def signup(payload: AccountSignupRequest) -> AccountSignupResponse:
    """Create a company account and tenant identity.

    In package mode, keys are shown once when an evaluation or paid package
    is activated.
    """
    try:
        # Note: Password is never logged or exposed
        result = signup_company_account(
            company_name=payload.company_name,
            email=payload.email,
            password=payload.password,
        )
        return AccountSignupResponse(**result)
    except InvalidCompanyNameError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except InvalidEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except WeakPasswordError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    except Exception as exc:
        logger.exception("Unexpected error during account signup: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create account",
        )


@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    response_model=AccountLoginResponse,
    dependencies=[Depends(check_ip_rate_limit(scope="login", limit=10))],
    summary="Log in to company account",
    description=(
        "Authenticates company credentials and issues a signed JWT session token."
    ),
)
def login(payload: AccountLoginRequest) -> AccountLoginResponse:
    """Authenticate company account credentials and return session token."""
    try:
        result = login_company_account(
            email=payload.email,
            password=payload.password,
        )
        return AccountLoginResponse(**result)
    except AuthenticationFailedError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        )
    except Exception as exc:
        logger.exception("Unexpected error during account login: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to authenticate account",
        )


@router.get(
    "/me",
    status_code=status.HTTP_200_OK,
    response_model=AccountMeResponse,
    summary="Get authenticated company profile",
    description=(
        "Retrieves company_name, tenant_id, and public_key for the authenticated "
        "account session. Never exposes private keys or passwords."
    ),
)
def get_me(
    current_account: dict[str, Any] = Depends(get_current_account),
) -> AccountMeResponse:
    """Return public company profile without private keys."""
    try:
        profile = get_account_me_profile(account_id=current_account["account_id"])
        return AccountMeResponse(**profile)
    except AccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    except Exception as exc:
        logger.exception("Unexpected error fetching account profile: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve profile",
        )


@router.post(
    "/keys/regenerate",
    status_code=status.HTTP_200_OK,
    response_model=AccountKeysRegenerateResponse,
    summary="Regenerate API keys",
    description=(
        "Invalidates the existing API key pair immediately and issues a brand new "
        "private and public key pair. Returns the private key strictly once."
    ),
)
def regenerate_keys(
    current_account: dict[str, Any] = Depends(get_current_account),
) -> AccountKeysRegenerateResponse:
    """Invalidate existing keys and issue a fresh pair for the authenticated tenant."""
    try:
        result = regenerate_account_keys(account_id=current_account["account_id"])
        return AccountKeysRegenerateResponse(**result)
    except AccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    except Exception as exc:
        logger.exception("Unexpected error regenerating keys: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to regenerate keys",
        )
