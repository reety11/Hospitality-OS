from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.state_machine import (
    ActivationBlockedError,
    InMemoryConfigPinStore,
    InMemoryOnboardingConfigDraftStore,
    InMemoryOnboardingGateRunStore,
    InMemoryOnboardingRunStore,
    InMemorySiteStore,
    InMemoryTenantStore,
    OnboardingService,
)


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _tenant_onboarding_config(*, require_gate: bool) -> dict:
    return {
        "config_version": "0.1.1",
        "enabled": True,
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
            "require_passing_gate_for_activation": require_gate,
            "required_checks": ["connector_health"],
        },
    }


def _site_onboarding_overrides() -> dict:
    return {
        "config_version": "0.1",
        "enabled": True,
        "site_onboarding_status": "in_progress",
        "telegram": {
            "bind_status": "bound",
            "site_managers_group_id": "-100123",
            "boh_managers_group_id": None,
            "ops_leadership_group_id": None,
        },
    }


def _write_config(tmp_path: Path, *, require_gate: bool) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"onboarding": _tenant_onboarding_config(require_gate=require_gate)},
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
        "agents": {"onboarding": _site_onboarding_overrides()},
    }
    _write_json(tmp_path / "tenant_config.json", tenant_config)
    _write_json(tmp_path / "site_config_site-1.json", site_config)


def _build_service(
    *,
    config_pin_store: InMemoryConfigPinStore,
    audit_log: InMemoryAuditLogStore,
    event_store: InMemoryEventLogStore,
) -> OnboardingService:
    return OnboardingService(
        run_store=InMemoryOnboardingRunStore(),
        gate_store=InMemoryOnboardingGateRunStore(),
        tenant_store=InMemoryTenantStore(),
        site_store=InMemorySiteStore(),
        config_store=InMemoryOnboardingConfigDraftStore(),
        config_pin_store=config_pin_store,
        audit_log=audit_log,
        event_store=event_store,
    )


def _seed_tenant_and_site(service: OnboardingService, now: datetime) -> None:
    service.create_tenant(
        tenant_id="tenant-1",
        display_name=None,
        actor_id=None,
        now=now,
    )
    service.create_site(
        tenant_id="tenant-1",
        site_id="site-1",
        display_name=None,
        actor_id=None,
        now=now,
    )


def test_activation_blocks_on_latest_failed_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_config(tmp_path, require_gate=True)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    audit_log = InMemoryAuditLogStore()
    event_store = InMemoryEventLogStore()
    config_pin_store = InMemoryConfigPinStore()
    service = _build_service(
        config_pin_store=config_pin_store,
        audit_log=audit_log,
        event_store=event_store,
    )
    now = datetime(2026, 1, 30, 12, 0, tzinfo=timezone.utc)
    _seed_tenant_and_site(service, now)

    service.run_gate(
        tenant_id="tenant-1",
        onboarding_run_id=None,
        gate_run_id="gate-1",
        status="passed",
        report={},
        actor_id=None,
        now=now,
    )
    later = now.replace(hour=13)
    service.run_gate(
        tenant_id="tenant-1",
        onboarding_run_id=None,
        gate_run_id="gate-2",
        status="failed",
        report={},
        actor_id=None,
        now=later,
    )

    with pytest.raises(ActivationBlockedError):
        service.activate(tenant_id="tenant-1", actor_id=None, now=later)

    tenant = service._tenant_store.get("tenant-1")
    site = service._site_store.get("tenant-1", "site-1")
    assert tenant is not None and tenant.status == "draft"
    assert site is not None and site.status == "draft"
    assert not any(event.event_type == "onboarding.completed" for event in event_store.list_all())


def test_activation_uses_latest_passing_gate_and_pins_configs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_config(tmp_path, require_gate=True)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    audit_log = InMemoryAuditLogStore()
    event_store = InMemoryEventLogStore()
    config_pin_store = InMemoryConfigPinStore()
    service = _build_service(
        config_pin_store=config_pin_store,
        audit_log=audit_log,
        event_store=event_store,
    )
    now = datetime(2026, 1, 30, 14, 0, tzinfo=timezone.utc)
    _seed_tenant_and_site(service, now)

    service.run_gate(
        tenant_id="tenant-1",
        onboarding_run_id=None,
        gate_run_id="gate-1",
        status="failed",
        report={},
        actor_id=None,
        now=now,
    )
    later = now.replace(hour=15)
    service.run_gate(
        tenant_id="tenant-1",
        onboarding_run_id=None,
        gate_run_id="gate-2",
        status="passed",
        report={},
        actor_id=None,
        now=later,
    )

    result = service.activate(tenant_id="tenant-1", actor_id="actor-1", now=later)

    assert result.activated is True
    assert result.tenant.status == "live"
    assert all(site.status == "live" for site in result.sites)

    pins = config_pin_store.list_for_tenant("tenant-1")
    assert {pin.config_type for pin in pins} == {"tenant", "site"}
    assert all(pin.config_version == "0.9" for pin in pins)

    actions = [entry.action for entry in audit_log.list_all()]
    assert "onboarding_activated" in actions
    assert "onboarding_config_pinned" in actions

    assert any(event.event_type == "onboarding.completed" for event in event_store.list_all())


def test_activation_allows_provider_override_without_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_config(tmp_path, require_gate=False)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    audit_log = InMemoryAuditLogStore()
    event_store = InMemoryEventLogStore()
    config_pin_store = InMemoryConfigPinStore()
    service = _build_service(
        config_pin_store=config_pin_store,
        audit_log=audit_log,
        event_store=event_store,
    )
    now = datetime(2026, 1, 30, 16, 0, tzinfo=timezone.utc)
    _seed_tenant_and_site(service, now)

    result = service.activate(tenant_id="tenant-1", actor_id="actor-1", now=now)

    assert result.activated is True
    assert result.tenant.status == "live"
    assert all(site.status == "live" for site in result.sites)
    assert any(event.event_type == "onboarding.completed" for event in event_store.list_all())
    assert config_pin_store.list_for_tenant("tenant-1")
