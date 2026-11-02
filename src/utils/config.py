"""Loads config/config.yaml and exposes it as a plain dict.

Usage:
    from src.utils.config import load_config
    cfg = load_config()
    cfg["paths"]["processed_dir"]
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from time import monotonic
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# pyrefly: ignore [missing-import]
from src.core.schema import CustomerSchema, FeatureSpec, ProductSchema

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"

# Default training readiness thresholds
MIN_CUSTOMERS_TO_TRAIN = 50
MIN_INTERACTIONS_TO_TRAIN = 200


def get_training_thresholds(
    config: dict | None = None, tenant_id: str | None = None
) -> tuple[int, int]:
    """Retrieve (min_customers, min_interactions) from config with defaults (50, 200)."""
    if config is None:
        try:
            config = load_config()
        except Exception:
            config = {}

    if tenant_id and isinstance(config, dict) and "tenants" in config:
        t_block = config["tenants"].get(tenant_id, {})
        if isinstance(t_block, dict):
            c = t_block.get("min_customers_to_train")
            i = t_block.get("min_interactions_to_train")
            if c is not None and i is not None:
                return int(c), int(i)

    training_cfg = config.get("training", {}) if isinstance(config, dict) else {}
    min_c = training_cfg.get("min_customers_to_train", MIN_CUSTOMERS_TO_TRAIN)
    min_i = training_cfg.get("min_interactions_to_train", MIN_INTERACTIONS_TO_TRAIN)
    return int(min_c), int(min_i)


# ---------------------------------------------------------------------------
# InteractionSourceConfig — mirrors the hardcoded constants in reshape_telco.py
# ---------------------------------------------------------------------------


@dataclass
class InteractionSourceConfig:
    """Parsed representation of ``data.interaction_source`` in config.yaml.

    Attributes:
        service_columns: All Telco service columns to include in the
            product/interaction tables.  Mirrors ``BINARY_SERVICE_COLUMNS``
            (plus ``InternetService``) in reshape_telco.py.
        positive_values: Cell values that mean the customer IS subscribed.
        negative_values: Cell values that mean the customer is NOT subscribed.
            Mirrors ``NEGATIVE_VALUES`` in reshape_telco.py.
    """

    service_columns: list[str] = field(default_factory=list)
    positive_values: list[str] = field(default_factory=list)
    negative_values: list[str] = field(default_factory=list)


def get_interaction_source_config(config: dict) -> InteractionSourceConfig:
    """Parse ``data.interaction_source`` from a loaded config dict.

    Args:
        config: The full config dict returned by :func:`load_config`.

    Returns:
        An :class:`InteractionSourceConfig` populated from the YAML block.

    Raises:
        KeyError: If ``data.interaction_source`` (or any required sub-key) is
            absent from the config.
    """
    block: dict = config["data"]["interaction_source"]
    return InteractionSourceConfig(
        service_columns=list(block["service_columns"]),
        positive_values=list(block["positive_values"]),
        negative_values=list(block["negative_values"]),
    )


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict:
    with open(config_path, "r") as f:
        config = yaml.safe_load(f) or {}
    if os.environ.get("STORAGE_BACKEND", config.get("storage", {}).get("backend", "local")).lower() == "s3" and (
        os.environ.get("STORAGE_S3_BUCKET") or os.environ.get("S3_BUCKET")
        or config.get("storage", {}).get("s3_bucket")
    ):
        from src.storage import get_storage_backend

        storage = get_storage_backend(config)
        # Per-tenant objects avoid concurrent companies overwriting one shared YAML file.
        cloud_tenants = _cloud_tenant_configs(
            storage.bucket_name, storage.prefix, int(monotonic() // 15)
        )
        config["tenants"] = {**config.get("tenants", {}), **cloud_tenants}
    return config


@lru_cache(maxsize=8)
def _cloud_tenant_configs(bucket: str, prefix: str, refresh_window: int) -> dict:
    from src.storage.s3_storage import S3Storage

    storage = S3Storage(bucket_name=bucket, prefix=prefix)
    tenants = {}
    for path in storage.list_files("config/tenants/"):
        if not path.startswith("config/tenants/") or not path.endswith(".yaml"):
            continue
        tenant_id = path.removeprefix("config/tenants/").removesuffix(".yaml")
        if not tenant_id or "/" in tenant_id or "\\" in tenant_id:
            continue
        block = yaml.safe_load(storage.read_file(path))
        if not isinstance(block, dict):
            raise ValueError(f"Invalid tenant configuration at {path}")
        tenants[tenant_id] = block
    return tenants


def clear_tenant_config_cache() -> None:
    """Make a newly confirmed tenant visible immediately in this API process."""
    _cloud_tenant_configs.cache_clear()


def resolve_path(relative_path: str | Path) -> Path:
    """Resolve a path from config.yaml relative to the project root."""
    return PROJECT_ROOT / relative_path


def _feature_spec_from_config(entry: dict) -> FeatureSpec:
    return FeatureSpec(
        name=entry["name"],
        dtype=entry["dtype"],
        allowed_values=entry.get("allowed_values"),
        encoding=entry.get("encoding", "passthrough"),
    )


def build_customer_schema_from_config(config: dict) -> CustomerSchema:
    """Build a ``CustomerSchema`` from ``config['data']['customer_features']``."""
    features = [
        _feature_spec_from_config(entry)
        for entry in config["data"]["customer_features"]
    ]
    return CustomerSchema(features=features)


def build_product_schema_from_config(config: dict) -> ProductSchema:
    """Build a ``ProductSchema`` from ``config['data']`` product fields."""
    data = config["data"]
    category = None
    if "product_category" in data:
        category = _feature_spec_from_config(data["product_category"])

    features = [
        _feature_spec_from_config(entry)
        for entry in data.get("product_features", [])
    ]
    return ProductSchema(features=features, category=category)


# ---------------------------------------------------------------------------
# Fix 1 — model feature-subset helpers
# ---------------------------------------------------------------------------


def build_content_based_feature_specs_from_config(config: dict) -> list[FeatureSpec]:
    """Return ``FeatureSpec`` objects for the content-based model's feature subset.

    The names are taken from ``model.content_based.features`` and resolved
    against the full ``CustomerSchema`` built from ``data.customer_features``.

    Raises ``KeyError`` if ``model.content_based.features`` is absent and
    ``ValueError`` if any listed name is not declared in ``customer_features``.
    """
    names: list[str] = config["model"]["content_based"]["features"]
    schema = build_customer_schema_from_config(config)
    return schema.feature_specs(names)


def get_content_feature_columns(config: dict) -> list[str]:
    """Return feature column names used by content-based / hybrid models."""
    specs = build_content_based_feature_specs_from_config(config)
    return [s.name for s in specs]



def build_ranking_feature_specs_from_config(
    config: dict,
) -> tuple[list[FeatureSpec], list[FeatureSpec]]:
    """Return ``(customer_specs, product_specs)`` for the ranking model.

    Customer specs are resolved against ``data.customer_features``.
    Product specs are resolved against the product schema
    (``data.product_category`` + ``data.product_features``).

    Raises ``ValueError`` if any name is not declared in the respective schema.
    """
    ranking_cfg = config["model"]["ranking"]

    customer_schema = build_customer_schema_from_config(config)
    customer_specs = customer_schema.feature_specs(ranking_cfg["customer_features"])

    product_schema = build_product_schema_from_config(config)
    product_specs = product_schema.feature_specs(ranking_cfg["product_features"])

    return customer_specs, product_specs


def validate_model_feature_lists(config: dict) -> None:
    """Validate that all feature names referenced under ``model`` exist in the schemas.

    Checks:
    - ``model.content_based.features`` are a subset of ``data.customer_features``
    - ``model.ranking.customer_features`` are a subset of ``data.customer_features``
    - ``model.ranking.product_features`` are a subset of the product schema
    - No duplicate names within any list

    Raises ``ValueError`` on the first problem found.
    """
    _validate_no_duplicates(
        config["model"]["content_based"]["features"],
        "model.content_based.features",
    )
    _validate_no_duplicates(
        config["model"]["ranking"]["customer_features"],
        "model.ranking.customer_features",
    )
    _validate_no_duplicates(
        config["model"]["ranking"]["product_features"],
        "model.ranking.product_features",
    )

    # Resolution raises ValueError for unknown names automatically.
    build_content_based_feature_specs_from_config(config)
    build_ranking_feature_specs_from_config(config)


def _validate_no_duplicates(names: list[str], list_name: str) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for name in names:
        if name in seen:
            duplicates.append(name)
        seen.add(name)
    if duplicates:
        joined = ", ".join(f"'{n}'" for n in duplicates)
        raise ValueError(f"{list_name}: duplicate feature names: {joined}")


# ---------------------------------------------------------------------------
# Tenant Configuration Dataclasses & Parsing
# ---------------------------------------------------------------------------


@dataclass
class DataSourceConfig:
    type: str
    path: str


@dataclass
class TenantCustomersConfig:
    id_column: str
    features: list[FeatureSpec]


@dataclass
class TenantProductsConfig:
    derived_from: str
    category_column: str | None = None
    id_column: str | None = None
    name_column: str | None = None


@dataclass
class TransactionalInteractionsConfig:
    customer_id_column: str
    product_id_column: str
    product_name_column: str | None = None
    quantity_column: str | None = None
    transaction_id_column: str | None = None
    exclude_invoice_prefix: str | None = None


@dataclass
class TenantInteractionsConfig:
    source: str
    interaction_source: InteractionSourceConfig | None = None
    transactional: TransactionalInteractionsConfig | None = None
    customer_id_column: str | None = None
    product_id_column: str | None = None
    product_name_column: str | None = None
    quantity_column: str | None = None
    transaction_id_column: str | None = None
    exclude_invoice_prefix: str | None = None

    def __post_init__(self) -> None:
        if self.transactional is not None:
            if self.customer_id_column is None:
                self.customer_id_column = self.transactional.customer_id_column
            if self.product_id_column is None:
                self.product_id_column = self.transactional.product_id_column
            if self.product_name_column is None:
                self.product_name_column = self.transactional.product_name_column
            if self.quantity_column is None:
                self.quantity_column = self.transactional.quantity_column
            if self.transaction_id_column is None:
                self.transaction_id_column = self.transactional.transaction_id_column
            if self.exclude_invoice_prefix is None:
                self.exclude_invoice_prefix = self.transactional.exclude_invoice_prefix
        elif self.customer_id_column and self.product_id_column:
            self.transactional = TransactionalInteractionsConfig(
                customer_id_column=self.customer_id_column,
                product_id_column=self.product_id_column,
                product_name_column=self.product_name_column,
                quantity_column=self.quantity_column,
                transaction_id_column=self.transaction_id_column,
                exclude_invoice_prefix=self.exclude_invoice_prefix,
            )


@dataclass
class TenantSegmentationConfig:
    field: str
    split: str = "median"
    threshold: float | None = None
    lower_label: str = "newer"
    upper_label: str = "established"
    category_value: str | None = None


@dataclass
class TenantConfig:
    tenant_id: str
    data_source: DataSourceConfig
    customers: TenantCustomersConfig
    products: TenantProductsConfig
    interactions: TenantInteractionsConfig
    segmentation: TenantSegmentationConfig | None = None
    catalog_feed_url: str | None = None


def get_tenant_config(config: dict, tenant_id: str) -> TenantConfig:
    """Parse and return a structured TenantConfig for the specified tenant_id.

    Reuses InteractionSourceConfig when interactions.source == "interaction_source".

    Args:
        config: Full config dict from :func:`load_config`.
        tenant_id: Key under `tenants` (e.g. 'telco_default').

    Returns:
        A structured TenantConfig object.

    Raises:
        KeyError: If top-level 'tenants' or tenant_id or any required sub-field is missing.
    """
    if "tenants" not in config:
        raise KeyError("Config is missing top-level section 'tenants'")
    tenants = config["tenants"]
    if not isinstance(tenants, dict) or tenant_id not in tenants:
        raise KeyError(f"Tenant '{tenant_id}' not found in config['tenants']")

    block = tenants[tenant_id]
    if not isinstance(block, dict):
        raise KeyError(f"Config for tenant '{tenant_id}' must be a dict")

    # 1. data_source
    if "data_source" not in block:
        raise KeyError(f"Tenant '{tenant_id}' missing required section 'data_source'")
    ds = block["data_source"]
    if not isinstance(ds, dict) or "type" not in ds:
        raise KeyError(f"Tenant '{tenant_id}' data_source missing required field 'type'")
    if "path" not in ds:
        raise KeyError(f"Tenant '{tenant_id}' data_source missing required field 'path'")
    data_source = DataSourceConfig(type=str(ds["type"]), path=str(ds["path"]))

    # 2. customers
    if "customers" not in block:
        raise KeyError(f"Tenant '{tenant_id}' missing required section 'customers'")
    cust = block["customers"]
    if not isinstance(cust, dict) or "id_column" not in cust:
        raise KeyError(f"Tenant '{tenant_id}' customers missing required field 'id_column'")
    if "features" not in cust:
        raise KeyError(f"Tenant '{tenant_id}' customers missing required field 'features'")
    features = [_feature_spec_from_config(entry) for entry in cust["features"]]
    customers = TenantCustomersConfig(
        id_column=str(cust["id_column"]),
        features=features,
    )

    # 3. products
    if "products" not in block:
        raise KeyError(f"Tenant '{tenant_id}' missing required section 'products'")
    prod = block["products"]
    if not isinstance(prod, dict) or "derived_from" not in prod:
        raise KeyError(f"Tenant '{tenant_id}' products missing required field 'derived_from'")
    derived_from = str(prod["derived_from"])
    cat_col = str(prod["category_column"]) if prod.get("category_column") is not None else None
    if derived_from != "transactional" and cat_col is None:
        raise KeyError(f"Tenant '{tenant_id}' products missing required field 'category_column'")
    id_col = str(prod["id_column"]) if prod.get("id_column") is not None else None
    name_col = str(prod["name_column"]) if prod.get("name_column") is not None else None
    if derived_from == "transactional" and id_col is None:
        inter_block = block.get("interactions", {})
        if isinstance(inter_block, dict) and "product_id_column" in inter_block:
            id_col = str(inter_block["product_id_column"])
        if name_col is None and isinstance(inter_block, dict) and "product_name_column" in inter_block:
            name_col = str(inter_block["product_name_column"])
        if id_col is None:
            raise KeyError(f"Tenant '{tenant_id}' products missing required field 'id_column'")

    products = TenantProductsConfig(
        derived_from=derived_from,
        category_column=cat_col,
        id_column=id_col,
        name_column=name_col,
    )

    # 4. interactions
    if "interactions" not in block:
        raise KeyError(f"Tenant '{tenant_id}' missing required section 'interactions'")
    inter = block["interactions"]
    if not isinstance(inter, dict) or "source" not in inter:
        raise KeyError(f"Tenant '{tenant_id}' interactions missing required field 'source'")
    source_name = str(inter["source"])
    isc: InteractionSourceConfig | None = None
    transactional_cfg: TransactionalInteractionsConfig | None = None
    if source_name == "interaction_source":
        isc = get_interaction_source_config(config)
    elif source_name == "transactional":
        if "customer_id_column" not in inter:
            raise KeyError(f"Tenant '{tenant_id}' interactions missing required field 'customer_id_column'")
        if "product_id_column" not in inter:
            raise KeyError(f"Tenant '{tenant_id}' interactions missing required field 'product_id_column'")
        transactional_cfg = TransactionalInteractionsConfig(
            customer_id_column=str(inter["customer_id_column"]),
            product_id_column=str(inter["product_id_column"]),
            product_name_column=str(inter["product_name_column"]) if inter.get("product_name_column") is not None else None,
            quantity_column=str(inter["quantity_column"]) if inter.get("quantity_column") is not None else None,
            transaction_id_column=str(inter["transaction_id_column"]) if inter.get("transaction_id_column") is not None else None,
            exclude_invoice_prefix=str(inter["exclude_invoice_prefix"]) if inter.get("exclude_invoice_prefix") is not None else None,
        )
    elif "service_columns" in inter:
        isc = InteractionSourceConfig(
            service_columns=list(inter["service_columns"]),
            positive_values=list(inter.get("positive_values", ["Yes"])),
            negative_values=list(inter.get("negative_values", ["No"])),
        )

    interactions = TenantInteractionsConfig(
        source=source_name,
        interaction_source=isc,
        transactional=transactional_cfg,
    )

    # 5. optional segmentation
    segmentation: TenantSegmentationConfig | None = None
    if "segmentation" in block and isinstance(block["segmentation"], dict):
        seg = block["segmentation"]
        if "field" in seg:
            thresh = None
            if "threshold" in seg and seg["threshold"] is not None:
                thresh = float(seg["threshold"])
            elif str(seg.get("split", "")).replace(".", "", 1).isdigit():
                thresh = float(seg["split"])
            split_type = str(seg.get("split", "median"))
            lower_lbl = str(
                seg.get("lower_label", "United Kingdom" if split_type == "categorical" else "newer")
            )
            upper_lbl = str(
                seg.get("upper_label", "Other" if split_type == "categorical" else "established")
            )
            cat_val = (
                str(seg.get("category_value", "United Kingdom"))
                if split_type == "categorical"
                else None
            )
            segmentation = TenantSegmentationConfig(
                field=str(seg["field"]),
                split=split_type,
                threshold=thresh,
                lower_label=lower_lbl,
                upper_label=upper_lbl,
                category_value=cat_val,
            )

    # 6. optional catalog_feed_url
    catalog_feed_url = block.get("catalog_feed_url")
    feed_url = (
        str(catalog_feed_url).strip()
        if catalog_feed_url is not None and str(catalog_feed_url).strip()
        else None
    )

    return TenantConfig(
        tenant_id=tenant_id,
        data_source=data_source,
        customers=customers,
        products=products,
        interactions=interactions,
        segmentation=segmentation,
        catalog_feed_url=feed_url,
    )


def _normalize_key_record(key: str, value: Any) -> dict[str, Any]:
    """Normalize raw key mapping entry into structured key record.

    Schema:
        - tenant_id: str
        - key_type: 'private' | 'public'
        - created_at: str | None (ISO-8601)
    """
    k_str = str(key).strip()
    if isinstance(value, dict):
        tenant_id = str(value.get("tenant_id", "")).strip()
        raw_type = value.get("key_type")
        if not raw_type:
            raw_type = "public" if k_str.startswith("pk-") else "private"
        key_type = "public" if str(raw_type).strip().lower() == "public" else "private"
        created_at = value.get("created_at")
        if created_at is not None:
            created_at = str(created_at)
        return {
            "tenant_id": tenant_id,
            "key_type": key_type,
            "created_at": created_at,
            "key_id": value.get("key_id"),
            "label": value.get("label"),
        }

    tenant_id = str(value).strip()
    key_type = "public" if k_str.startswith("pk-") else "private"
    return {
        "tenant_id": tenant_id,
        "key_type": key_type,
        "created_at": None,
    }


def get_tenant_auth_records(config: dict | None = None) -> dict[str, dict[str, Any]]:
    """Retrieve structured tenant API key records.

    Each record contains:
        - tenant_id (str)
        - key_type ('private' | 'public')
        - created_at (str | None)

    Reads from SSM Parameter Store / Secrets Manager in AWS mode, or local YAML in local mode.
    """
    if config is None or not isinstance(config, dict):
        try:
            loaded = load_config()
            config = loaded if isinstance(loaded, dict) else {}
        except Exception:
            config = {}

    storage_cfg = config.get("storage", {}) if isinstance(config, dict) else {}
    backend = os.environ.get(
        "STORAGE_BACKEND", storage_cfg.get("backend", "local")
    ).strip().lower()

    raw_mapping: dict[Any, Any] = {}

    if backend == "s3":
        import boto3

        region = (
            os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or storage_cfg.get("region")
            or "us-east-1"
        )

        secret_name = (
            os.environ.get("TENANTS_AUTH_SECRET_NAME")
            or storage_cfg.get("tenants_auth_secret_name")
        )
        if secret_name:
            sm = boto3.client("secretsmanager", region_name=region)
            resp = sm.get_secret_value(SecretId=secret_name)
            val = resp.get("SecretString", "")
            data = json.loads(val)
        else:
            param_name = (
                os.environ.get("TENANTS_AUTH_SSM_PARAM")
                or os.environ.get("TENANTS_AUTH_PARAM")
                or storage_cfg.get("tenants_auth_ssm_param")
                or "/ai_pod/tenants_auth"
            )
            ssm = boto3.client("ssm", region_name=region)
            resp = ssm.get_parameter(Name=param_name, WithDecryption=True)
            val = resp["Parameter"]["Value"]
            data = json.loads(val)

        if isinstance(data, dict):
            raw_mapping = data.get("tenants_auth", data)
        else:
            raise ValueError(
                f"Invalid tenant auth data loaded from AWS: expected JSON object, got {type(data)}"
            )
    else:
        # Local / dev mode: Read from config/tenants_auth.local.yaml
        local_path = resolve_path("config/tenants_auth.local.yaml")
        if local_path.exists():
            with open(local_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            if isinstance(data, dict):
                raw_mapping = data.get("tenants_auth", data)
        elif "tenants_auth" in config and isinstance(config["tenants_auth"], dict):
            raw_mapping = config["tenants_auth"]
        else:
            example_path = resolve_path("config/tenants_auth.example.yaml")
            if example_path.exists():
                with open(example_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                if isinstance(data, dict):
                    raw_mapping = data.get("tenants_auth", data)

    return {
        str(k): _normalize_key_record(str(k), v)
        for k, v in raw_mapping.items()
    }


def get_tenant_auth_mapping(config: dict | None = None) -> dict[str, str]:
    """Retrieve tenant API key to tenant_id mapping.

    - In local/dev mode (STORAGE_BACKEND != 's3'), reads from `config/tenants_auth.local.yaml`.
    - In AWS mode (STORAGE_BACKEND == 's3'), reads from SSM Parameter Store (or Secrets Manager if specified).

    Args:
        config: Loaded config dictionary. If None, loaded via `load_config()`.

    Returns:
        Dictionary mapping api_key -> tenant_id.
    """
    records = get_tenant_auth_records(config)
    return {k: rec["tenant_id"] for k, rec in records.items()}


def get_accounts_records(config: dict | None = None) -> dict[str, dict[str, Any]]:
    """Retrieve company accounts records from secure storage.

    Convenience wrapper around :func:`src.accounts.storage.get_accounts_records`.
    """
    from src.accounts.storage import get_accounts_records as _get_accounts

    return _get_accounts(config)



def get_storage_backend(config: dict | None = None):
    """Convenience accessor to instantiate the configured storage backend.

    See :func:`src.storage.get_storage_backend`.
    """
    from src.storage import get_storage_backend as _get_backend

    return _get_backend(config)


def get_tenant_rate_limit(
    tenant_id: str,
    scope: str = "recommendations",
    config: dict | None = None,
) -> int:
    """Return configured requests-per-minute rate limit for tenant and scope.

    Reads from `config['tenants'][tenant_id]['rate_limit']`.
    Defaults to 60 for recommendations and 5 for onboarding if unspecified.
    """
    if config is None:
        try:
            config = load_config()
        except Exception:
            config = {}

    default_limits = {
        "recommendations": 60,
        "onboarding": 5,
        "tracking": 120,
    }
    fallback_limit = default_limits.get(scope, 60)

    tenants = config.get("tenants", {})
    tenant_block = tenants.get(tenant_id, {})
    rl_block = tenant_block.get("rate_limit")

    if isinstance(rl_block, int):
        return rl_block
    elif isinstance(rl_block, dict):
        if scope in rl_block and isinstance(rl_block[scope], int):
            return rl_block[scope]
        if "requests_per_minute" in rl_block and isinstance(rl_block["requests_per_minute"], int):
            return rl_block["requests_per_minute"]
        if "default" in rl_block and isinstance(rl_block["default"], int):
            return rl_block["default"]
    elif isinstance(rl_block, str):
        parts = rl_block.split("/")[0].strip()
        if parts.isdigit():
            return int(parts)

    return fallback_limit



