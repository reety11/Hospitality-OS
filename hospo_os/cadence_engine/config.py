from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from hospo_os.cadence_engine.shift_report_modules import resolve_shift_report_module_ids
from hospo_os.config.loader import (
    ConfigValidationError,
    load_config_files,
    load_schema_pointer,
    validate_config,
)
from hospo_os.util.deep_merge import deep_merge

CONFIG_DIR_ENV = "HOSPO_CONFIG_DIR"
TENANT_CONFIG_FILENAME = "tenant_config.json"
SITE_CONFIG_TEMPLATE = "site_config_{site_id}.json"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _schema_dir() -> Path:
    return _repo_root() / "docs" / "schemas"


def _config_root() -> Path:
    env_path = os.environ.get(CONFIG_DIR_ENV)
    if env_path:
        return Path(env_path)
    return Path.cwd()


def _config_paths(site_id: str) -> tuple[Path, Path]:
    config_root = _config_root()
    tenant_path = config_root / TENANT_CONFIG_FILENAME
    site_path = config_root / SITE_CONFIG_TEMPLATE.format(site_id=site_id)
    return tenant_path, site_path


def _require_matching_ids(
    tenant_id: str,
    site_id: str,
    tenant: dict[str, Any],
    site: dict[str, Any],
) -> None:
    if tenant.get("tenant_id") != tenant_id:
        raise ConfigValidationError(
            f"Tenant config tenant_id mismatch: expected {tenant_id}, got {tenant.get('tenant_id')}"
        )
    if site.get("site_id") != site_id:
        raise ConfigValidationError(
            f"Site config site_id mismatch: expected {site_id}, got {site.get('site_id')}"
        )


def _load_cadence_schemas(schema_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    tenant_schema_pointer = schema_dir / "cadence_engine_config.schema.latest.json"
    site_schema_pointer = schema_dir / "cadence_engine_site_overrides.schema.latest.json"
    return (
        load_schema_pointer(tenant_schema_pointer),
        load_schema_pointer(site_schema_pointer),
    )


def get_effective_cadence_config(tenant_id: str, site_id: str) -> dict[str, Any]:
    """Load tenant/site configs and return merged Cadence Engine policy."""

    tenant_path, site_path = _config_paths(site_id)
    schema_dir = _schema_dir()
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    loaded = load_config_files(tenant_path, site_path, tenant_schema, site_schema)
    _require_matching_ids(tenant_id, site_id, loaded.tenant, loaded.site)

    tenant_policy = loaded.tenant.get("agents", {}).get("cadence_engine")
    if not isinstance(tenant_policy, dict):
        raise ConfigValidationError("Missing agents.cadence_engine policy in tenant config")

    site_override_raw = loaded.site.get("agents", {}).get("cadence_engine")
    if site_override_raw is None:
        site_override = {}
        validate_override = False
    elif isinstance(site_override_raw, dict):
        site_override = site_override_raw
        validate_override = True
    else:
        raise ConfigValidationError("Invalid agents.cadence_engine overrides in site config")

    tenant_schema_obj, site_schema_obj = _load_cadence_schemas(schema_dir)
    validate_config(tenant_policy, tenant_schema_obj)
    if validate_override:
        validate_config(site_override, site_schema_obj)

    merged = deep_merge(tenant_policy, site_override)
    resolve_shift_report_module_ids(merged)
    return merged
