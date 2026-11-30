"""Authenticated billing endpoints for the React application."""

from __future__ import annotations

import logging
import re
from typing import Any

import requests
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from src.accounts.session import get_current_account
from src.monetization.entitlements import (
    create_paddle_checkout,
    create_paddle_portal_session,
    get_entitlement,
    get_paddle_catalog,
    request_paddle_plan_change,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/billing", tags=["billing"])


class CheckoutSelection(BaseModel):
    plan_code: str
    interval: str


class PlanChangeSelection(BaseModel):
    plan_code: str
    interval: str | None = None


@router.get("/catalog")
def catalog(
    request: Request,
    response: Response,
    _: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    """Return browser-safe sandbox metadata and a trusted country hint if present."""
    response.headers["Cache-Control"] = "no-store"
    try:
        result = get_paddle_catalog()
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        logger.warning("Paddle catalog unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle sandbox pricing is unavailable") from exc
    for header in ("cf-ipcountry", "x-vercel-ip-country", "cloudfront-viewer-country"):
        country = request.headers.get(header, "").upper()
        if re.fullmatch(r"[A-Z]{2}", country) and country not in {"XX", "T1"}:
            result["country_code"] = country
            break
    return result


@router.get("/public-catalog")
def public_catalog(request: Request, response: Response) -> dict[str, Any]:
    """Expose only browser-safe plan metadata before account creation."""
    result = catalog(request, response, {})
    return {key: result[key] for key in ("environment", "client_token", "tiers", "country_code") if key in result}


@router.post("/checkout")
def checkout(
    selection: CheckoutSelection,
    response: Response,
    account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    """Create an intent for the signed-in tenant and a server-selected price."""
    response.headers["Cache-Control"] = "no-store"
    if selection.plan_code not in {"starter", "growth", "scale"} or selection.interval not in {"month", "year"}:
        raise HTTPException(status_code=400, detail="Choose a valid plan and billing interval")
    try:
        return create_paddle_checkout(account["tenant_id"], selection.plan_code, selection.interval)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 409:
            try:
                detail = exc.response.json().get("detail", "Checkout cannot continue right now")
            except ValueError:
                detail = "Checkout cannot continue right now"
            if not isinstance(detail, str):
                detail = "Checkout cannot continue right now"
            raise HTTPException(status_code=409, detail=detail) from exc
        logger.warning("Paddle checkout failed for tenant %s: %s", account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle sandbox checkout is unavailable") from exc
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        logger.warning("Paddle checkout failed for tenant %s: %s", account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle sandbox checkout is unavailable") from exc


@router.get("/status")
def status(
    response: Response,
    account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    """Show verified subscription state; a browser redirect never activates it."""
    response.headers["Cache-Control"] = "no-store"
    snapshot = get_entitlement(account["tenant_id"], refresh=True)
    if not snapshot:
        return {"status": "none", "plan_code": None}
    return {
        "status": snapshot["status"],
        "plan_code": snapshot["plan_code"],
        "period_start": snapshot.get("period_start"),
        "period_end": snapshot.get("period_end"),
        "included_personalized": snapshot.get("included_personalized"),
        "included_events": snapshot.get("included_events"),
        "rate_limit_rpm": snapshot.get("rate_limit_rpm"),
        "usage": snapshot.get("usage", {}),
        "stale": snapshot.get("stale", False),
        "scheduled_change_action": snapshot.get("scheduled_change_action"),
        "scheduled_change_at": snapshot.get("scheduled_change_at"),
        "current_interval": snapshot.get("current_interval"),
        "pending_plan_code": snapshot.get("pending_plan_code"),
        "pending_effective_at": snapshot.get("pending_effective_at"),
        "plan_change_review_needed": snapshot.get("plan_change_review_needed", False),
    }


@router.post("/plan-change/preview")
def preview_plan_change(
    selection: PlanChangeSelection,
    account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    try:
        return request_paddle_plan_change(account["tenant_id"], selection.plan_code, preview=True, interval=selection.interval)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in {400, 403, 409}:
            raise HTTPException(status_code=409, detail=exc.response.json().get("detail", "Plan change unavailable")) from exc
        raise HTTPException(status_code=503, detail="Paddle could not preview the plan change") from exc
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/plan-change")
def change_plan(
    selection: PlanChangeSelection,
    account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, Any]:
    try:
        return request_paddle_plan_change(account["tenant_id"], selection.plan_code, preview=False, interval=selection.interval)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in {400, 403, 409}:
            raise HTTPException(status_code=409, detail=exc.response.json().get("detail", "Plan change unavailable")) from exc
        raise HTTPException(status_code=503, detail="Paddle could not change the plan") from exc
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/portal-session")
def portal_session(
    response: Response,
    action: str = "overview",
    account: dict[str, Any] = Depends(get_current_account),
) -> dict[str, str]:
    """Resolve Paddle customer ownership from the login session on the server."""
    response.headers["Cache-Control"] = "no-store"
    if action not in {"overview", "cancel"}:
        raise HTTPException(status_code=400, detail="Invalid portal action")
    try:
        return {"url": create_paddle_portal_session(account["tenant_id"], action)}
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 409:
            raise HTTPException(status_code=409, detail="No Paddle subscription exists for this account") from exc
        logger.warning("Paddle portal failed for tenant %s: %s", account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle customer portal is unavailable") from exc
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        logger.warning("Paddle portal failed for tenant %s: %s", account["tenant_id"], type(exc).__name__)
        raise HTTPException(status_code=503, detail="Paddle customer portal is unavailable") from exc
