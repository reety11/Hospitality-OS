from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from hospo_os.util.deep_merge import deep_merge


class ConfigValidationError(RuntimeError):
    pass


def require_config_dir(env_var: str = "HOSPO_CONFIG_DIR") -> Path:
    env_path = os.environ.get(env_var)
    if not env_path:
        raise ConfigValidationError(
            f"{env_var} is required; set it to the directory containing tenant/site config files."
        )
    config_dir = Path(env_path)
    if not config_dir.exists():
        raise ConfigValidationError(f"{env_var} points to missing directory: {config_dir}")
    if not config_dir.is_dir():
        raise ConfigValidationError(f"{env_var} must point to a directory: {config_dir}")
    return config_dir


@dataclass(frozen=True)
class LoadedConfig:
    tenant: dict[str, Any]
    site: dict[str, Any]
    effective: dict[str, Any]


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def resolve_schema(schema: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    """Resolve local $ref pointers to concrete schema objects.

    Only local file refs are resolved; external refs are left intact.
    """

    if "$ref" in schema and isinstance(schema["$ref"], str):
        ref = schema["$ref"]
        if ref.startswith("http://") or ref.startswith("https://"):
            return schema
        ref_path = (base_dir / ref).resolve()
        ref_schema = load_json(ref_path)
        return resolve_schema(ref_schema, ref_path.parent)

    resolved: dict[str, Any] = {}
    for key, value in schema.items():
        if isinstance(value, dict):
            resolved[key] = resolve_schema(value, base_dir)
        elif isinstance(value, list):
            resolved[key] = [
                resolve_schema(item, base_dir) if isinstance(item, dict) else item for item in value
            ]
        else:
            resolved[key] = value
    return resolved


def load_schema_pointer(pointer_path: Path) -> dict[str, Any]:
    pointer = load_json(pointer_path)
    schema = resolve_schema(pointer, pointer_path.parent)
    return schema


def validate_config(config: dict[str, Any], schema: dict[str, Any]) -> None:
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(config), key=lambda e: e.path)
    if errors:
        first = errors[0]
        path = ".".join([str(p) for p in first.path]) or "<root>"
        raise ConfigValidationError(f"Config validation error at {path}: {first.message}")


def _load_json_config(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = load_json(path)
    except FileNotFoundError as exc:
        raise ConfigValidationError(f"Missing {label} config at {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigValidationError(
            f"{label} config at {path} is not valid JSON: {exc.msg}"
        ) from exc
    return payload


def validate_required_configs(
    *,
    config_dir: Path,
    tenant_schema_pointer: Path,
    site_schema_pointer: Path,
    tenant_filename: str = "tenant_config.json",
    site_glob: str = "site_config_*.json",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    tenant_schema = load_schema_pointer(tenant_schema_pointer)
    site_schema = load_schema_pointer(site_schema_pointer)

    tenant_path = config_dir / tenant_filename
    tenant_config = _load_json_config(tenant_path, "tenant")
    try:
        validate_config(tenant_config, tenant_schema)
    except ConfigValidationError as exc:
        message = f"Tenant config at {tenant_path} failed schema validation: {exc}"
        raise ConfigValidationError(message) from exc

    site_paths = sorted(config_dir.glob(site_glob))
    if not site_paths:
        raise ConfigValidationError(
            f"Missing site config file matching {site_glob} in {config_dir}"
        )

    site_configs: list[dict[str, Any]] = []
    for site_path in site_paths:
        site_config = _load_json_config(site_path, f"site ({site_path.name})")
        try:
            validate_config(site_config, site_schema)
        except ConfigValidationError as exc:
            raise ConfigValidationError(
                f"Site config at {site_path} failed schema validation: {exc}"
            ) from exc
        site_configs.append(site_config)
    return tenant_config, site_configs


def load_config_files(
    tenant_config_path: Path,
    site_config_path: Path,
    tenant_schema_pointer: Path,
    site_schema_pointer: Path,
) -> LoadedConfig:
    tenant_schema = load_schema_pointer(tenant_schema_pointer)
    site_schema = load_schema_pointer(site_schema_pointer)

    tenant_config = load_json(tenant_config_path)
    site_config = load_json(site_config_path)

    validate_config(tenant_config, tenant_schema)
    validate_config(site_config, site_schema)

    effective = deep_merge(tenant_config, site_config)
    return LoadedConfig(tenant=tenant_config, site=site_config, effective=effective)
