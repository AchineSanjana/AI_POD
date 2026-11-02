"""Onboarding API endpoints for dataset upload, validation, confirmation, and training."""

from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

import pandas as pd
import yaml
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel

from scripts.onboard_tenant import _apply_overrides, save_tenant_to_config
from src.api.auth import TENANT_AUTH_MAPPING, get_current_tenant, load_tenant_auth
from src.api.rate_limiter import check_rate_limit
from src.api.recommendations import clear_model_cache
from src.api.schemas import (
    ColumnProfileInfo,
    OnboardConfirmRequest,
    OnboardConfirmResponse,
    OnboardStatusResponse,
    OnboardTrainRequest,
    OnboardTrainResponse,
    OnboardUploadResponse,
    OnboardValidateRequest,
    OnboardValidateResponse,
)
from src.data.adapters.generic_config_adapter import GenericConfigAdapter
from src.models.ranking_model import LearnedRankingRecommender
from src.onboarding.config_generator import (
    _validate_tenant_config,
    generate_review_summary,
    generate_tenant_config,
)
from src.onboarding.profiler import profile_dataframe
from src.storage import get_storage_backend
from src.storage.base_storage import StorageBackend
from src.storage.s3_storage import S3Storage
from src.utils.config import (
    clear_tenant_config_cache,
    get_tenant_auth_mapping,
    get_tenant_config,
    load_config,
    resolve_path,
)
from src.utils.persistence import save_model

logger = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# Active background training threads tracked by tenant_id
_ACTIVE_TRAINING_THREADS: dict[str, threading.Thread] = {}


def _get_status_file_path(tenant_id: str) -> str:
    """Logical path to tenant training status file."""
    return f"status/{tenant_id}.json"


def _save_training_status(
    tenant_id: str,
    status_val: str,
    message: str,
    storage: StorageBackend,
    model_path: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Persist tenant training status JSON in storage."""
    data = {
        "tenant_id": tenant_id,
        "status": status_val,
        "status_url": "/v1/onboard/status",
        "message": message,
        "model_path": model_path,
        "error": error,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    payload = json.dumps(data, indent=2).encode("utf-8")
    storage.write_file(_get_status_file_path(tenant_id), payload)
    return data


def _load_training_status(
    tenant_id: str,
    storage: StorageBackend,
) -> dict[str, Any] | None:
    """Read tenant training status JSON from storage if it exists."""
    path = _get_status_file_path(tenant_id)
    if not storage.exists(path):
        return None
    try:
        content = storage.read_file(path)
        return json.loads(content.decode("utf-8"))
    except Exception:
        return None


def _execute_training_job(tenant_id: str, config: dict) -> None:
    """Worker function that runs data adaptation and model training in the background."""
    storage = get_storage_backend(config)
    _save_training_status(
        tenant_id=tenant_id,
        status_val="running",
        message=f"Training job for tenant '{tenant_id}' is running.",
        storage=storage,
    )
    try:
        specs = None
        try:
            tenant_cfg = get_tenant_config(config, tenant_id)
            adapter = GenericConfigAdapter(tenant_cfg, storage=storage)
            customers, products, interactions = adapter.run()
            specs = tenant_cfg.customers.features
        except Exception as cfg_err:
            # Fall back to processed tables in storage if tenant is not configured in config.yaml
            cust_path = f"data/processed/{tenant_id}/customers.csv"
            prod_path = f"data/processed/{tenant_id}/products.csv"
            int_path = f"data/processed/{tenant_id}/interactions.csv"
            if storage.exists(cust_path) and storage.exists(prod_path) and storage.exists(int_path):
                customers = pd.read_csv(io.BytesIO(storage.read_file(cust_path)))
                products = pd.read_csv(io.BytesIO(storage.read_file(prod_path)))
                interactions = pd.read_csv(io.BytesIO(storage.read_file(int_path)))
            elif storage.exists(int_path):
                interactions = pd.read_csv(io.BytesIO(storage.read_file(int_path)))
                if storage.exists(cust_path):
                    customers = pd.read_csv(io.BytesIO(storage.read_file(cust_path)))
                else:
                    c_col = "customer_id" if "customer_id" in interactions.columns else interactions.columns[0]
                    customers = pd.DataFrame({"customer_id": interactions[c_col].dropna().unique()})
                if storage.exists(prod_path):
                    products = pd.read_csv(io.BytesIO(storage.read_file(prod_path)))
                else:
                    p_col = "product_id" if "product_id" in interactions.columns else interactions.columns[1]
                    products = pd.DataFrame({"product_id": interactions[p_col].dropna().unique()})
            else:
                raise cfg_err

        # Merge newly arrived interactions from data/processed/{tenant_id}/interactions.csv
        proc_int_path = f"data/processed/{tenant_id}/interactions.csv"
        if storage.exists(proc_int_path):
            try:
                proc_bytes = storage.read_file(proc_int_path)
                proc_df = pd.read_csv(io.BytesIO(proc_bytes))
                if not proc_df.empty and "customer_id" in proc_df.columns and "product_id" in proc_df.columns:
                    interactions = pd.concat([interactions, proc_df], ignore_index=True)
                    interactions = interactions.drop_duplicates(subset=["customer_id", "product_id"], keep="last")
            except Exception as e:
                logger.warning("Could not merge processed interactions for %s: %s", tenant_id, e)

        # Merge in-memory queued tracking events if present
        try:
            from src.api.tracking import get_queued_events

            queued = get_queued_events(tenant_id)
            if queued:
                q_rows = []
                for ev in queued:
                    cid = ev.get("customer_id")
                    pid = ev.get("product_id")
                    if cid and pid:
                        q_rows.append({"customer_id": str(cid), "product_id": str(pid), "weight": float(ev.get("quantity") or 1.0)})
                if q_rows:
                    q_df = pd.DataFrame(q_rows)
                    interactions = pd.concat([interactions, q_df], ignore_index=True)
                    interactions = interactions.drop_duplicates(subset=["customer_id", "product_id"], keep="last")
        except Exception:
            pass

        model = LearnedRankingRecommender(
            customer_specs=specs
        ).fit(
            customers=customers,
            products=products,
            interactions=interactions,
        )

        model_path = f"models/{tenant_id}/final_model.joblib"
        save_model(model, model_path, storage=storage)
        clear_model_cache()

        _save_training_status(
            tenant_id=tenant_id,
            status_val="complete",
            message=f"Model successfully trained and saved to {model_path} for tenant '{tenant_id}'.",
            storage=storage,
            model_path=model_path,
        )
    except Exception as exc:
        logger.exception("Training failed for tenant %s: %s", tenant_id, exc)
        _save_training_status(
            tenant_id=tenant_id,
            status_val="failed",
            message=f"Training failed for tenant '{tenant_id}': {exc}",
            storage=storage,
            error=str(exc),
        )
    finally:
        _ACTIVE_TRAINING_THREADS.pop(tenant_id, None)


def _start_background_training(tenant_id: str, config: dict) -> threading.Thread:
    """FastAPI BackgroundTasks entrypoint: spawns worker thread and tracks it."""
    thread = threading.Thread(
        target=_execute_training_job,
        args=(tenant_id, config),
        name=f"train-worker-{tenant_id}",
        daemon=True,
    )
    _ACTIVE_TRAINING_THREADS[tenant_id] = thread
    thread.start()
    return thread


def recover_interrupted_training() -> None:
    """Resume S3-backed jobs left queued/running by a previous API process."""
    config = load_config()
    storage = get_storage_backend(config)
    if not isinstance(storage, S3Storage):
        return
    for tenant_id in config.get("tenants", {}):
        job = _load_training_status(tenant_id, storage)
        if job and job.get("status") in {"queued", "running"}:
            logger.warning("Resuming interrupted onboarding training for %s", tenant_id)
            _start_background_training(tenant_id, config)


router = APIRouter(
    prefix="/onboard",
    tags=["onboard"],
    dependencies=[Depends(check_rate_limit(scope="onboarding"))],
)


@router.post(
    "/upload",
    response_model=OnboardUploadResponse,
    summary="Upload raw tenant dataset",
    description="Upload raw dataset content (CSV format or JSON with csv_content/source_path) for tenant onboarding.",
)
async def upload_dataset(
    request: Request,
    tenant_id: str = Depends(get_current_tenant),
) -> OnboardUploadResponse:
    """Upload raw dataset file for the authenticated tenant."""
    content_type = request.headers.get("content-type", "").lower()
    raw_bytes: bytes = b""
    target_filename = f"{tenant_id}_raw.csv"

    if "multipart/form-data" in content_type:
        form = await request.form()
        for _, value in form.items():
            if hasattr(value, "read"):
                raw_bytes = await value.read()
                break
            elif isinstance(value, str) and value.strip():
                raw_bytes = value.strip().encode("utf-8")
                break
    elif "application/json" in content_type:
        try:
            body_json = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Malformed JSON in request body")

        if not isinstance(body_json, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")

        if "csv_content" in body_json:
            content = str(body_json["csv_content"]).strip()
            if not content:
                raise HTTPException(
                    status_code=400, detail="Uploaded dataset content cannot be empty"
                )
            raw_bytes = content.encode("utf-8")
        elif "source_path" in body_json and body_json["source_path"]:
            if (os.environ.get("AI_POD_ENV", "").lower() == "production"
                    or os.environ.get("STORAGE_BACKEND", "").lower() == "s3"):
                raise HTTPException(status_code=400, detail="source_path upload is disabled in deployed mode")
            src_p = resolve_path(body_json["source_path"])
            if not src_p.exists():
                src_p = Path(body_json["source_path"])
            if not src_p.exists():
                raise HTTPException(
                    status_code=400, detail=f"Source file not found: {body_json['source_path']}"
                )
            raw_bytes = src_p.read_bytes()
        else:
            raise HTTPException(
                status_code=400,
                detail="JSON upload payload must provide 'csv_content' or 'source_path'",
            )
    else:
        raw_bytes = await request.body()

    if not raw_bytes or not raw_bytes.strip():
        raise HTTPException(status_code=400, detail="Uploaded dataset content cannot be empty")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Dataset exceeds the 10 MB upload limit")

    try:
        df = pd.read_csv(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse CSV dataset: {exc}")

    if df.empty:
        raise HTTPException(status_code=400, detail="Dataset must contain at least one row of data")

    rel_path = f"data/raw/{target_filename}"
    get_storage_backend(load_config()).write_file(rel_path, raw_bytes)
    return OnboardUploadResponse(
        tenant_id=tenant_id,
        file_path=rel_path,
        rows=len(df),
        columns=list(df.columns),
        message=f"Successfully uploaded {len(df)} rows and {len(df.columns)} columns for tenant '{tenant_id}'.",
    )


def _load_tenant_data(tenant_id: str, custom_file: str | None = None) -> tuple[str, bytes]:
    """Read only this tenant's dataset through the configured storage backend."""
    config = load_config()
    storage = get_storage_backend(config)
    uploaded = f"data/raw/{tenant_id}_raw.csv"
    allowed = {uploaded}
    if tenant_id in config.get("tenants", {}):
        allowed.add(get_tenant_config(config, tenant_id).data_source.path)
    if custom_file:
        requested = custom_file.replace("\\", "/")
        if requested not in allowed:
            raise HTTPException(status_code=403, detail="Dataset does not belong to this tenant")
        paths = [requested]
    else:
        paths = [uploaded, *sorted(allowed - {uploaded})]
    for path in paths:
        if storage.exists(path):
            return path, storage.read_file(path)
    raise HTTPException(
        status_code=404,
        detail=f"No raw dataset found for tenant '{tenant_id}'. Upload one first via /v1/onboard/upload.",
    )


@router.post(
    "/validate",
    response_model=OnboardValidateResponse,
    summary="Validate and profile tenant dataset",
    description="Inspects the tenant's raw dataset, auto-generates candidate configuration, and flags ambiguous fields.",
)
def validate_dataset(
    payload: OnboardValidateRequest | None = None,
    tenant_id: str = Depends(get_current_tenant),
) -> OnboardValidateResponse:
    """Validate and profile the tenant's raw dataset."""
    data_file_path, data_file_bytes = _load_tenant_data(
        tenant_id, custom_file=payload.data_file if payload else None
    )

    try:
        df = pd.read_csv(io.BytesIO(data_file_bytes))
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Unable to read dataset at {data_file_path}: {exc}"
        )

    if df.empty:
        raise HTTPException(status_code=400, detail="Raw dataset contains no rows")

    try:
        report = profile_dataframe(df)
        candidate_config = generate_tenant_config(report, tenant_id=tenant_id, data_source_path=data_file_path)
        summary = generate_review_summary(report)
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Profiling failed for dataset: {exc}"
        )

    needs_review = [
        ColumnProfileInfo(
            name=c.name,
            inferred_type=c.suggested_dtype,
            suggested_dtype=c.suggested_dtype,
            confidence_score=c.confidence_score,
            needs_review=c.needs_review,
            review_reason=c.review_reason,
        )
        for c in report
        if c.needs_review
    ]

    return OnboardValidateResponse(
        tenant_id=tenant_id,
        is_valid=True,
        candidate_config=candidate_config,
        needs_review=needs_review,
        summary=summary,
    )


@router.post(
    "/confirm",
    response_model=OnboardConfirmResponse,
    summary="Confirm and save tenant configuration",
    description="Applies column decisions/overrides and saves tenant configuration to the configured storage backend.",
)
def confirm_onboarding(
    payload: OnboardConfirmRequest,
    tenant_id: str = Depends(get_current_tenant),
) -> OnboardConfirmResponse:
    """Validate and persist this tenant's configuration."""
    data_file_path, data_file_bytes = _load_tenant_data(tenant_id)
    df = pd.read_csv(io.BytesIO(data_file_bytes))
    report = profile_dataframe(df)

    if payload.candidate_config:
        config_block = dict(payload.candidate_config)
    else:
        config_block = generate_tenant_config(report, tenant_id=tenant_id, data_source_path=data_file_path)

    # A caller may edit feature mappings, but cannot point training at another
    # company's object or a container-local path.
    source_block = config_block.setdefault("data_source", {})
    if not isinstance(source_block, dict):
        raise HTTPException(status_code=400, detail="data_source must be an object")
    source_block["path"] = data_file_path

    if payload.overrides:
        _apply_overrides(config_block, report, payload.overrides)

    try:
        _validate_tenant_config(config_block, tenant_id)
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Tenant configuration validation failed: {exc}"
        )

    try:
        config = load_config()
        storage = get_storage_backend(config)
        if isinstance(storage, S3Storage):
            storage.write_file(f"config/tenants/{tenant_id}.yaml", yaml.safe_dump(config_block, sort_keys=False).encode("utf-8"))
            clear_tenant_config_cache()
        else:
            save_tenant_to_config(tenant_id, config_block)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Failed to persist tenant configuration: {exc}"
        )

    return OnboardConfirmResponse(
        tenant_id=tenant_id,
        status="confirmed",
        config_saved=True,
        message=f"Configuration for tenant '{tenant_id}' successfully saved.",
    )


@router.post(
    "/train",
    response_model=OnboardTrainResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Train recommendation model for tenant",
    description="Asynchronously executes data adapter transformations and trains the recommendation model in the background.",
)
def train_tenant(
    background_tasks: BackgroundTasks,
    payload: OnboardTrainRequest | None = None,
    tenant_id: str = Depends(get_current_tenant),
) -> OnboardTrainResponse:
    """Asynchronously train and persist recommendation model artifacts for the authenticated tenant."""
    config = load_config()
    tenants = config.get("tenants", {})
    if tenant_id not in tenants:
        raise HTTPException(
            status_code=404,
            detail=f"Tenant '{tenant_id}' configuration not found in config.yaml or tenant storage. Run /v1/onboard/confirm first.",
        )

    try:
        tenant_cfg = get_tenant_config(config, tenant_id)
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Invalid tenant configuration for '{tenant_id}': {exc}"
        )

    storage = get_storage_backend(config)
    if not storage.exists(tenant_cfg.data_source.path):
        raise HTTPException(
            status_code=404,
            detail=f"Raw dataset file '{tenant_cfg.data_source.path}' not found in storage.",
        )

    # Check if a training job is already active for this tenant
    current_status = _load_training_status(tenant_id, storage=storage)
    active_thread = _ACTIVE_TRAINING_THREADS.get(tenant_id)
    if (
        (active_thread and active_thread.is_alive())
        or (current_status and current_status.get("status") in ("queued", "running"))
    ):
        return OnboardTrainResponse(
            tenant_id=tenant_id,
            status=current_status.get("status", "running") if current_status else "running",
            status_url="/v1/onboard/status",
            message=f"Training job for tenant '{tenant_id}' is already in progress.",
            trained=False,
            model_path=None,
        )

    # Persist initial 'queued' status
    _save_training_status(
        tenant_id=tenant_id,
        status_val="queued",
        message=f"Training job for tenant '{tenant_id}' has been queued.",
        storage=storage,
    )

    # Dispatch to FastAPI BackgroundTasks
    background_tasks.add_task(_start_background_training, tenant_id=tenant_id, config=config)

    return OnboardTrainResponse(
        tenant_id=tenant_id,
        status="queued",
        status_url="/v1/onboard/status",
        message=f"Training job for tenant '{tenant_id}' accepted and queued in background.",
        trained=False,
        model_path=None,
    )


@router.get(
    "/status",
    response_model=OnboardStatusResponse,
    summary="Get tenant onboarding lifecycle status",
    description="Inspects background training status and artifact readiness for the authenticated tenant.",
)
def get_onboarding_status(
    tenant_id: str = Depends(get_current_tenant),
) -> OnboardStatusResponse:
    """Check the onboarding status and artifact readiness for the authenticated tenant."""
    config = load_config()
    tenants = config.get("tenants", {})
    has_config = tenant_id in tenants

    storage = get_storage_backend(config)
    has_data = False
    raw_candidate = f"data/raw/{tenant_id}_raw.csv"
    if storage.exists(raw_candidate):
        has_data = True
    elif has_config:
        try:
            t_cfg = get_tenant_config(config, tenant_id)
            if storage.exists(t_cfg.data_source.path):
                has_data = True
        except Exception:
            pass

    model_path = f"models/{tenant_id}/final_model.joblib"
    has_model = storage.exists(model_path)
    if not has_model and tenant_id == "telco_default":
        has_model = storage.exists("models/final_model.joblib")
        if has_model:
            model_path = "models/final_model.joblib"

    # 1. Check if an explicit training status file exists in storage
    status_data = _load_training_status(tenant_id, storage=storage)
    if status_data:
        train_status = status_data.get("status")
        if train_status in ("queued", "running"):
            return OnboardStatusResponse(
                tenant_id=tenant_id,
                status=train_status,
                has_data=has_data,
                has_config=has_config,
                has_model=False,
                model_path=None,
                error=None,
                message=status_data.get(
                    "message", f"Training is currently {train_status} for tenant '{tenant_id}'."
                ),
            )
        elif train_status == "failed":
            return OnboardStatusResponse(
                tenant_id=tenant_id,
                status="failed",
                has_data=has_data,
                has_config=has_config,
                has_model=has_model,
                model_path=None,
                error=status_data.get("error"),
                message=status_data.get(
                    "message", f"Training failed for tenant '{tenant_id}': {status_data.get('error')}"
                ),
            )
        elif train_status == "complete":
            saved_model_path = status_data.get("model_path") or model_path
            return OnboardStatusResponse(
                tenant_id=tenant_id,
                status="complete",
                has_data=has_data,
                has_config=has_config,
                has_model=True,
                model_path=saved_model_path,
                error=None,
                message=status_data.get(
                    "message",
                    f"Model successfully trained and saved to {saved_model_path} for tenant '{tenant_id}'.",
                ),
            )
        elif train_status in ("ready_to_train", "ready-to-train"):
            return OnboardStatusResponse(
                tenant_id=tenant_id,
                status="ready_to_train",
                has_data=has_data,
                has_config=has_config,
                has_model=has_model,
                model_path=model_path if has_model else None,
                error=None,
                message=status_data.get(
                    "message",
                    f"Tenant '{tenant_id}' has reached required data thresholds and is ready to train.",
                ),
            )

    # 2. Fall back to inferred onboarding state when no status file exists
    if has_model and has_config:
        status_str = "active"
        msg = f"Tenant '{tenant_id}' is active and ready to serve recommendations."
    elif has_config and has_data:
        status_str = "ready_to_train"
        msg = f"Tenant '{tenant_id}' configuration is confirmed. Call /v1/onboard/train to build model."
    elif has_data:
        status_str = "needs_configuration"
        msg = f"Tenant '{tenant_id}' dataset is uploaded. Call /v1/onboard/validate to inspect schema."
    else:
        status_str = "not_started"
        msg = f"Tenant '{tenant_id}' has not uploaded data. Call /v1/onboard/upload to begin."

    return OnboardStatusResponse(
        tenant_id=tenant_id,
        status=status_str,
        has_data=has_data,
        has_config=has_config,
        has_model=has_model,
        model_path=model_path if has_model else None,
        error=None,
        message=msg,
    )


from datetime import datetime, timezone
from src.utils.config import get_tenant_auth_records
from src.utils.key_manager import issue_tenant_keys


class RegisterKeyRequest(BaseModel):
    tenant_id: str
    api_key: str | None = None
    key_type: str = "private"


class IssueKeysPayload(BaseModel):
    tenant_id: str
    private_key: str | None = None
    public_key: str | None = None


# Unauthenticated onboarding router for public discovery and registration
open_router = APIRouter(
    prefix="/onboard",
    tags=["onboard"],
)


def _require_local_legacy_key_tools() -> None:
    """Legacy key discovery/issuance is only for local demos and tests."""
    if (os.environ.get("AI_POD_ENV", "").strip().lower() == "production"
            or os.environ.get("MONETIZATION_KEY_GATING", "").strip().lower() in {"1", "true", "yes"}
            or os.environ.get("STORAGE_BACKEND", "").strip().lower() == "s3"):
        raise HTTPException(status_code=404, detail="Not found")


@open_router.get(
    "/keys",
    summary="List configured tenant authentication keys",
    description="Returns list of configured tenant IDs, their API keys, and key types.",
)
def list_tenant_keys() -> list[dict[str, Any]]:
    _require_local_legacy_key_tools()
    config = load_config()
    records = get_tenant_auth_records(config)
    load_tenant_auth(config)

    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for k, rec in records.items():
        items.append({
            "tenant_id": rec["tenant_id"],
            "api_key": k,
            "key_type": rec.get("key_type", "private"),
            "created_at": rec.get("created_at"),
        })
        seen_keys.add(k)

    # Include fallback demo tenant default keys if not configured
    cfg_tenants = config.get("tenants", {})
    if isinstance(cfg_tenants, dict):
        for t in cfg_tenants.keys():
            default_sk = f"sk-{t}-xxxx"
            if default_sk not in seen_keys:
                items.append({
                    "tenant_id": t,
                    "api_key": default_sk,
                    "key_type": "private",
                    "created_at": None,
                })
                TENANT_AUTH_MAPPING[default_sk] = t

    return sorted(items, key=lambda x: (x["tenant_id"], x["api_key"]))


@open_router.post(
    "/register-key",
    summary="Register a new tenant API key",
    description="Registers a new tenant_id and API key for onboarding.",
)
def register_tenant_key(payload: RegisterKeyRequest) -> dict[str, Any]:
    _require_local_legacy_key_tools()
    tenant_id = payload.tenant_id.strip()
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id cannot be blank")

    api_key = payload.api_key.strip() if payload.api_key else f"sk-{tenant_id}-xxxx"
    key_type = "public" if (payload.key_type == "public" or api_key.startswith("pk-")) else "private"
    now_iso = datetime.now(timezone.utc).isoformat()

    record = {
        "tenant_id": tenant_id,
        "key_type": key_type,
        "created_at": now_iso,
    }

    local_path = resolve_path("config/tenants_auth.local.yaml")
    data = {}
    if local_path.exists():
        with open(local_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

    if "tenants_auth" not in data or not isinstance(data["tenants_auth"], dict):
        data["tenants_auth"] = {}

    data["tenants_auth"][api_key] = record
    with open(local_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False)

    # Immediately register in in-memory auth cache
    load_tenant_auth()
    return {
        "status": "ok",
        "tenant_id": tenant_id,
        "api_key": api_key,
        "key_type": key_type,
        "created_at": now_iso,
    }


@open_router.post(
    "/issue-keys",
    summary="Issue both private and public API keys for a tenant",
    description="Generates and returns both a private organization key and a public client key for the tenant.",
)
def issue_keys_endpoint(payload: IssueKeysPayload) -> dict[str, Any]:
    _require_local_legacy_key_tools()
    tenant_id = payload.tenant_id.strip()
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id cannot be blank")

    try:
        result = issue_tenant_keys(
            tenant_id=tenant_id,
            private_key=payload.private_key,
            public_key=payload.public_key,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return result



