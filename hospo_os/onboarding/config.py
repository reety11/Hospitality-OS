from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from hospo_os.config.loader import (
    ConfigValidationError,
    LoadedConfig,
    load_config_files,
    load_json,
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


def _load_onboarding_schemas(schema_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    tenant_schema_pointer = schema_dir / "onboarding_config.schema.latest.json"
    site_schema_pointer = schema_dir / "onboarding_site_overrides.schema.latest.json"
    return (
        load_schema_pointer(tenant_schema_pointer),
        load_schema_pointer(site_schema_pointer),
    )


def get_effective_onboarding_config(tenant_id: str, site_id: str) -> dict[str, Any]:
    """Load tenant/site configs and return merged Onboarding config."""

    tenant_path, site_path = _config_paths(site_id)
    schema_dir = _schema_dir()
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    loaded = load_config_files(tenant_path, site_path, tenant_schema, site_schema)
    _require_matching_ids(tenant_id, site_id, loaded.tenant, loaded.site)

    tenant_policy = loaded.tenant.get("agents", {}).get("onboarding")
    if not isinstance(tenant_policy, dict):
        raise ConfigValidationError("Missing agents.onboarding policy in tenant config")

    site_override_raw = loaded.site.get("agents", {}).get("onboarding")
    if site_override_raw is None:
        site_override = {}
        validate_override = False
    elif isinstance(site_override_raw, dict):
        site_override = site_override_raw
        validate_override = True
    else:
        raise ConfigValidationError("Invalid agents.onboarding overrides in site config")

    tenant_schema_obj, site_schema_obj = _load_onboarding_schemas(schema_dir)
    validate_config(tenant_policy, tenant_schema_obj)
    if validate_override:
        validate_config(site_override, site_schema_obj)

    merged = deep_merge(tenant_policy, site_override)
    return merged


def load_tenant_site_config(tenant_id: str, site_id: str) -> LoadedConfig:
    """Load validated tenant + site config payloads for activation pinning."""
    tenant_path, site_path = _config_paths(site_id)
    schema_dir = _schema_dir()
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    loaded = load_config_files(tenant_path, site_path, tenant_schema, site_schema)
    _require_matching_ids(tenant_id, site_id, loaded.tenant, loaded.site)
    return loaded


def _ensure_onboarding_site_overrides(site_config: dict[str, Any]) -> dict[str, Any]:
    agents = site_config.setdefault("agents", {})
    if not isinstance(agents, dict):
        raise ConfigValidationError("Invalid agents configuration in site config")
    onboarding = agents.get("onboarding")
    if onboarding is None:
        onboarding = {
            "config_version": "0.1",
            "enabled": True,
            "site_onboarding_status": "not_started",
            "telegram": {
                "bind_status": "unbound",
                "site_managers_group_id": None,
                "boh_managers_group_id": None,
                "ops_leadership_group_id": None,
            },
        }
        agents["onboarding"] = onboarding
    if not isinstance(onboarding, dict):
        raise ConfigValidationError("Invalid agents.onboarding overrides in site config")
    onboarding.setdefault("config_version", "0.1")
    onboarding.setdefault("enabled", True)
    onboarding.setdefault("site_onboarding_status", "not_started")
    telegram = onboarding.get("telegram")
    if telegram is None:
        telegram = {}
        onboarding["telegram"] = telegram
    if not isinstance(telegram, dict):
        raise ConfigValidationError("Invalid agents.onboarding.telegram overrides in site config")
    telegram.setdefault("bind_status", "unbound")
    telegram.setdefault("site_managers_group_id", None)
    telegram.setdefault("boh_managers_group_id", None)
    telegram.setdefault("ops_leadership_group_id", None)
    return site_config


def update_site_onboarding_telegram_binding(
    *,
    tenant_id: str,
    site_id: str,
    group_type: str,
    chat_id: str,
    bind_status: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Update site_config.agents.onboarding.telegram group bindings for a site."""
    if not tenant_id:
        raise ConfigValidationError("Missing tenant_id")
    _site_path = _config_paths(site_id)[1]
    if not _site_path.exists():
        raise ConfigValidationError(f"Site config not found at {_site_path}")
    site_config = load_json(_site_path)
    if site_config.get("site_id") != site_id:
        raise ConfigValidationError(
            f"Site config site_id mismatch: expected {site_id}, got {site_config.get('site_id')}"
        )
    site_config = _ensure_onboarding_site_overrides(site_config)
    telegram = site_config["agents"]["onboarding"]["telegram"]
    field_map = {
        "site_managers": "site_managers_group_id",
        "boh_managers": "boh_managers_group_id",
        "ops_leadership": "ops_leadership_group_id",
    }
    field = field_map.get(group_type)
    if not field:
        raise ConfigValidationError(f"Unsupported group_type '{group_type}'")
    updated = False
    normalized_chat_id = str(chat_id)
    if telegram.get(field) != normalized_chat_id:
        telegram[field] = normalized_chat_id
        updated = True
    if bind_status:
        if telegram.get("bind_status") != bind_status:
            telegram["bind_status"] = bind_status
            updated = True
    schema_dir = _schema_dir()
    site_schema = schema_dir / "site_config.schema.latest.json"
    validate_config(site_config, load_schema_pointer(site_schema))
    if updated:
        _site_path.write_text(json.dumps(site_config, indent=2, sort_keys=True))
    return site_config, updated
