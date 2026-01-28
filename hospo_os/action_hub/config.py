from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from hospo_os.config.loader import ConfigValidationError, load_config_files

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


def get_effective_action_hub_policy(tenant_id: str, site_id: str) -> dict[str, Any]:
    """Load tenant/site configs, validate schemas, and return merged Action Hub policy."""

    tenant_path, site_path = _config_paths(site_id)
    schema_dir = _schema_dir()
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    loaded = load_config_files(tenant_path, site_path, tenant_schema, site_schema)
    _require_matching_ids(tenant_id, site_id, loaded.tenant, loaded.site)

    policy = loaded.effective.get("agents", {}).get("action_hub")
    if not isinstance(policy, dict):
        raise ConfigValidationError("Missing agents.action_hub policy in effective config")
    return policy


def get_effective_config(tenant_id: str, site_id: str) -> dict[str, Any]:
    """Load tenant/site configs, validate schemas, and return merged config."""

    tenant_path, site_path = _config_paths(site_id)
    schema_dir = _schema_dir()
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    loaded = load_config_files(tenant_path, site_path, tenant_schema, site_schema)
    _require_matching_ids(tenant_id, site_id, loaded.tenant, loaded.site)
    return loaded.effective
