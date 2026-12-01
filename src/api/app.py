import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(PROJECT_ROOT / ".env")

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.api.auth import (
    get_current_tenant,
    get_key_record,
    is_request_allowed_for_key,
    load_tenant_auth,
)
from src.api.onboarding import get_onboarding_status
from src.api.onboarding import open_router as open_onboarding_router
from src.api.onboarding import router as onboarding_router
from src.api.rate_limiter import check_rate_limit
from src.api.recommendations import router as recommendations_router
from src.api.retrain import router as retrain_router
from src.api.tracking import router as tracking_router
from src.api.ui import build_home_page, router as ui_router
from src.api.accounts import router as accounts_router
from src.api.billing import router as billing_router
from src.api.catalog import router as catalog_router, public_router as public_catalog_router
from src.api.dashboard import router as dashboard_router
from src.integrations.shopify.api import router as shopify_router
from src.utils.config import PROJECT_ROOT


@asynccontextmanager
async def lifespan(app: FastAPI):
    import logging
    logger = logging.getLogger("src.api.app")
    logger.info("AI_POD Recommendations API starting up (binding=0.0.0.0:8000)")
    logger.info("Serving /v1/recommendations, /v1/track, and demo portals")

    # Email delivery status logging
    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    is_prod = (
        os.environ.get("ENV", "").strip().lower() in ("production", "prod")
        or os.environ.get("AI_POD_ENV", "").strip().lower() in ("production", "prod")
    )
    if smtp_host:
        logger.info("Email delivery: SMTP via %s", smtp_host)
    else:
        logger.info("Email delivery: CONSOLE ONLY (SMTP_HOST not set)")
        if is_prod:
            logger.error("Production environment has no SMTP_HOST configured; email delivery disabled")

    # JWT secret startup check
    jwt_secret = os.environ.get("JWT_SECRET_KEY", "").strip()
    if not jwt_secret:
        if is_prod:
            logger.error("JWT_SECRET_KEY is not set in production environment!")
            raise RuntimeError("JWT_SECRET_KEY must be set in production environment")
        else:
            logger.warning("JWT_SECRET_KEY is not set; using insecure default for development")

    load_tenant_auth()

    # Start background telemetry flusher
    from src.telemetry import flush_telemetry, start_telemetry_flusher, stop_telemetry_flusher
    start_telemetry_flusher(5.0)

    worker = None
    if os.environ.get("ENABLE_TRACKING_WORKER", "").strip().lower() in ("true", "1", "yes"):
        from src.queue.tracking_worker import start_background_tracking_worker
        worker = start_background_tracking_worker()
    yield
    if worker:
        worker.stop()
    stop_telemetry_flusher()
    flush_telemetry()


app = FastAPI(
    title="AI_POD Recommendations & Onboarding API",
    version="1.0.0",
    description="Multi-tenant recommendations engine and automated dataset onboarding API.",
    lifespan=lifespan,
)

cors_origins_env = os.environ.get("CORS_ORIGINS", "").strip()
if cors_origins_env:
    allowed_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]
else:
    allowed_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5500",
        "http://127.0.0.1:5500",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=[
        "*",
        "Authorization",
        "Content-Type",
        "X-API-Key",
        "X-Session-Token",
        "X-AIPOD-Source",
        "If-Match",
        "X-Catalog-Version",
        "authorization",
        "content-type",
        "x-api-key",
        "x-session-token",
        "x-aipod-source",
        "if-match",
        "x-catalog-version",
    ],
    expose_headers=["*", "ETag", "X-Catalog-Version", "etag", "x-catalog-version"],
)


@app.middleware("http")
async def enforce_public_key_restrictions(request: Request, call_next):
    """Server-side restriction: public keys are only allowed for POST /v1/track and GET /v1/recommendations."""
    x_api_key = request.headers.get("x-api-key") or request.headers.get("X-API-Key")
    if x_api_key:
        record = get_key_record(x_api_key)
        if record and record.get("key_type") == "public":
            if not is_request_allowed_for_key("public", request.method, request.url.path):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": (
                            f"Forbidden: Public API keys are only permitted for POST /v1/track and "
                            f"GET /v1/recommendations. Action '{request.method} {request.url.path}' is not allowed."
                        )
                    },
                )
    return await call_next(request)


# ---------------------------------------------------------------------------
# Versioned /v1 Public API Router
# ---------------------------------------------------------------------------
v1_router = APIRouter(prefix="/v1")
v1_router.include_router(recommendations_router)
v1_router.include_router(tracking_router)
v1_router.include_router(onboarding_router)
v1_router.include_router(open_onboarding_router)
v1_router.include_router(shopify_router)
v1_router.include_router(retrain_router)
v1_router.include_router(accounts_router)
v1_router.include_router(billing_router)
v1_router.include_router(dashboard_router)
v1_router.include_router(catalog_router)
v1_router.include_router(public_catalog_router)


@v1_router.get("/sdk.js", include_in_schema=False)
@app.get("/sdk.js", include_in_schema=False)
def serve_sdk_file():
    """Serve the client tracking & recommendation JavaScript SDK."""
    sdk_path = PROJECT_ROOT / "static" / "sdk.js"
    if sdk_path.exists():
        return FileResponse(
            sdk_path,
            media_type="application/javascript",
            headers={
                "Cache-Control": "public, max-age=300",
                "Access-Control-Allow-Origin": "*",
            },
        )
    return HTMLResponse("// SDK file not found", status_code=404)


# Mount static directory for asset delivery (e.g. /static/sdk.js)
static_dir = PROJECT_ROOT / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

frontend_dist_assets = PROJECT_ROOT / "frontend" / "dist" / "assets"
if frontend_dist_assets.exists():
    app.mount("/assets", StaticFiles(directory=str(frontend_dist_assets)), name="frontend-assets")

app.include_router(v1_router)


class DemoConfigPayload(BaseModel):
    demo_name: str
    public_key: str
    base_url: str | None = None


def get_request_origin(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto")
    host = request.headers.get("x-forwarded-host")
    if proto and host:
        proto = proto.split(",")[0].strip()
        host = host.split(",")[0].strip()
        return f"{proto}://{host}".rstrip("/")
    if host:
        host = host.split(",")[0].strip()
        proto = request.url.scheme
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.post("/v1/demo/save-config", include_in_schema=False)
@app.post("/demo/save-config", include_in_schema=False)
@app.post("/api/demo-credentials", include_in_schema=False)
def save_demo_config(payload: DemoConfigPayload, request: Request):
    """Persist demo public keys so they survive refreshes and server restarts."""
    import json
    saved_file = PROJECT_ROOT / "config" / "demo_saved_keys.json"
    data = {}
    if saved_file.exists():
        try:
            data = json.loads(saved_file.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    origin = get_request_origin(request)
    data[payload.demo_name] = {
        "public_key": payload.public_key,
        "base_url": payload.base_url or origin,
    }
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"status": "saved", "demo_name": payload.demo_name}


@app.get("/v1/demo/saved-config", include_in_schema=False)
@app.get("/demo/saved-config", include_in_schema=False)
@app.get("/api/demo-credentials", include_in_schema=False)
def get_saved_demo_config(request: Request, demo: str | None = Query(None)):
    import json
    saved_file = PROJECT_ROOT / "config" / "demo_saved_keys.json"
    origin = get_request_origin(request)
    data = {}
    if saved_file.exists():
        try:
            data = json.loads(saved_file.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    # Treat missing or empty base_url as request origin
    processed = {}
    for k, v in data.items():
        entry = dict(v) if isinstance(v, dict) else {"public_key": str(v)}
        if not entry.get("base_url"):
            entry["base_url"] = origin
        processed[k] = entry

    if demo:
        return processed.get(demo, {"base_url": origin})
    return processed

# ---------------------------------------------------------------------------
# Legacy & UI Routers (Backward Compatibility)
# ---------------------------------------------------------------------------
app.include_router(ui_router)
app.include_router(recommendations_router)
app.include_router(tracking_router)
app.include_router(onboarding_router)
app.include_router(open_onboarding_router)
app.include_router(shopify_router)
app.include_router(retrain_router)
app.include_router(accounts_router)
# dashboard_router is mounted under /v1 (v1_router) so /dashboard/* routes serve the SPA
app.include_router(catalog_router)


@app.get(
    "/onboarding/status",
    include_in_schema=False,
    dependencies=[Depends(check_rate_limit(scope="onboarding"))],
)
def legacy_onboarding_status(tenant_id: str = Depends(get_current_tenant)):
    return get_onboarding_status(tenant_id)


@app.get("/api", response_class=HTMLResponse)
def read_root():
    return HTMLResponse(
        "<h1>Recommendations API</h1><p>Open <a href='/'>the demo UI</a> or <a href='/docs'>/docs</a>.</p>"
    )


@app.get("/onboarding", response_class=HTMLResponse)
@app.get("/onboarding.html", response_class=HTMLResponse)
@app.get("/demo/onboarding", response_class=HTMLResponse)
@app.get("/demo/onboarding.html", response_class=HTMLResponse)
def onboarding_portal():
    portal_file = PROJECT_ROOT / "demo" / "onboarding.html"
    if portal_file.exists():
        return HTMLResponse(portal_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Onboarding Portal Not Found</h1>", status_code=404)


@app.get("/storefront", response_class=HTMLResponse)
@app.get("/storefront.html", response_class=HTMLResponse)
@app.get("/demo/storefront.html", response_class=HTMLResponse)
def storefront_portal():
    storefront_file = PROJECT_ROOT / "demo" / "storefront.html"
    if storefront_file.exists():
        return HTMLResponse(storefront_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Storefront Not Found</h1>", status_code=404)


@app.get("/instacart", response_class=HTMLResponse)
@app.get("/instacart_grocery.html", response_class=HTMLResponse)
@app.get("/demo/instacart_grocery.html", response_class=HTMLResponse)
def instacart_grocery_portal():
    grocery_file = PROJECT_ROOT / "demo" / "instacart_grocery.html"
    if grocery_file.exists():
        return HTMLResponse(grocery_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Grocery Storefront Not Found</h1>", status_code=404)


@app.get("/hm", response_class=HTMLResponse)
@app.get("/hm_fashion.html", response_class=HTMLResponse)
@app.get("/demo/hm_fashion.html", response_class=HTMLResponse)
def hm_fashion_portal():
    fashion_file = PROJECT_ROOT / "demo" / "hm_fashion.html"
    if fashion_file.exists():
        return HTMLResponse(fashion_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Fashion Storefront Not Found</h1>", status_code=404)


@app.get("/telco", response_class=HTMLResponse)
@app.get("/mobitel", response_class=HTMLResponse)
@app.get("/telco.html", response_class=HTMLResponse)
@app.get("/telco_portal.html", response_class=HTMLResponse)
@app.get("/demo/telco_portal.html", response_class=HTMLResponse)
def telco_portal():
    telco_file = PROJECT_ROOT / "demo" / "telco_portal.html"
    if telco_file.exists():
        return HTMLResponse(telco_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Telco Portal Not Found</h1>", status_code=404)


@app.get("/similar", response_class=HTMLResponse)
@app.get("/similar_products.html", response_class=HTMLResponse)
@app.get("/demo/similar_products.html", response_class=HTMLResponse)
def similar_products_portal():
    similar_file = PROJECT_ROOT / "demo" / "similar_products.html"
    if similar_file.exists():
        return HTMLResponse(similar_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Similar Products Demo Not Found</h1>", status_code=404)


@app.get("/test-sdk", response_class=HTMLResponse)
@app.get("/test_sdk.html", response_class=HTMLResponse)
@app.get("/demo/test_sdk.html", response_class=HTMLResponse)
def test_sdk_page():
    page_file = PROJECT_ROOT / "demo" / "test_sdk.html"
    if page_file.exists():
        return HTMLResponse(page_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Test SDK Page Not Found</h1>", status_code=404)


@app.get("/demo", response_class=HTMLResponse)
@app.get("/demo/", response_class=HTMLResponse)
def demo_ui_portal():
    return HTMLResponse(build_home_page())


@app.get("/", response_class=HTMLResponse)
@app.get("/features", response_class=HTMLResponse)
@app.get("/how-it-works", response_class=HTMLResponse)
@app.get("/signup", response_class=HTMLResponse)
@app.get("/signin", response_class=HTMLResponse)
@app.get("/verify-email", response_class=HTMLResponse)
@app.get("/welcome", response_class=HTMLResponse)
@app.get("/activate-plan", response_class=HTMLResponse)
@app.get("/dashboard", response_class=HTMLResponse)
@app.get("/dashboard/{full_path:path}", response_class=HTMLResponse)
@app.get("/onboarding/{full_path:path}", response_class=HTMLResponse)
def ui_root():
    frontend_dist_index = PROJECT_ROOT / "frontend" / "dist" / "index.html"
    if frontend_dist_index.exists():
        return FileResponse(frontend_dist_index)
    return HTMLResponse(build_home_page())


@app.get("/health")
def health_check():
    return {"status": "ok"}
