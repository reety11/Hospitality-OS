from __future__ import annotations

import json
from pathlib import Path

import pytest

from hospo_os.config.loader import ConfigValidationError
from hospo_os.onboarding.config import get_effective_onboarding_config


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _tenant_onboarding_config(*, config_version: str = "0.1.1", enabled: bool = True) -> dict:
    return {
        "config_version": config_version,
        "enabled": enabled,
        "required_connectors": ["opentable", "toast", "xero"],
        "backfill": {
            "xero_months": 12,
            "toast_days": 180,
            "opentable_days": 180,
        },
        "llm": {
            "enabled": False,
            "max_calls_per_onboarding_run": 0,
            "max_tokens_per_onboarding_run": 0,
            "allowed_purposes": ["explain_to_human_summary"],
        },
        "clarifications": {
            "provider_first": True,
            "max_open_clarifications": 10,
            "escalate_to_client_after_days": 0,
        },
        "telegram": {
            "primary_channel": True,
            "require_bot_admin": True,
            "require_pin_permission": True,
            "max_onboarding_dms_per_user_per_day": 3,
            "invite_token_single_use": True,
            "invite_token_ttl_minutes": 10080,
            "require_invite_token": True,
            "whitelist_enforced": True,
        },
        "cleanroom_gate": {
            "enabled": True,
            "require_passing_gate_for_activation": True,
            "required_checks": ["connector_health"],
        },
    }


def _site_onboarding_overrides(*, enabled: bool = False) -> dict:
    return {
        "config_version": "0.1",
        "enabled": enabled,
        "site_onboarding_status": "in_progress",
        "telegram": {
            "bind_status": "bound",
            "site_managers_group_id": "12345",
            "boh_managers_group_id": None,
            "ops_leadership_group_id": None,
        },
    }


def test_onboarding_config_merge_respects_site_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"onboarding": _tenant_onboarding_config(enabled=True)},
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
        "agents": {"onboarding": _site_onboarding_overrides(enabled=False)},
    }

    tenant_path = tmp_path / "tenant_config.json"
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    merged = get_effective_onboarding_config("tenant-1", "site-1")
    assert merged["enabled"] is False
    assert merged["telegram"]["bind_status"] == "bound"
    assert merged["telegram"]["site_managers_group_id"] == "12345"
    assert merged["telegram"]["require_invite_token"] is True
    assert merged["backfill"]["xero_months"] == 12


def test_onboarding_config_requires_latest_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"onboarding": _tenant_onboarding_config(config_version="0.1")},
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
    }

    tenant_path = tmp_path / "tenant_config.json"
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    with pytest.raises(ConfigValidationError):
        get_effective_onboarding_config("tenant-1", "site-1")
