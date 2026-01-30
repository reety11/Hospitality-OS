from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.cleanroom_gate import CleanroomGateRunner
from hospo_os.onboarding.connectors import (
    CONNECTOR_OPENTABLE,
    CONNECTOR_STATUS_HEALTHY,
    CONNECTOR_TOAST,
    CONNECTOR_XERO,
    ConnectorStatus,
    InMemoryConnectorStatusStore,
)
from hospo_os.onboarding.state_machine import (
    InMemoryOnboardingConfigDraftStore,
    InMemoryOnboardingGateRunStore,
    InMemoryOnboardingRunStore,
    InMemorySiteStore,
    InMemoryTenantStore,
    OnboardingService,
)
from hospo_os.telegram.client import InMemoryTelegramClient


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _tenant_onboarding_config() -> dict:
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
            "require_passing_gate_for_activation": True,
            "required_checks": [
                "connector_health",
                "telegram_permissions",
                "config_validation",
                "shift_report_to_action_hub_smoke",
            ],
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


def _write_config(tmp_path: Path) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"onboarding": _tenant_onboarding_config()},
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
    gate_runner: CleanroomGateRunner,
    event_store: InMemoryEventLogStore,
) -> OnboardingService:
    return OnboardingService(
        run_store=InMemoryOnboardingRunStore(),
        gate_store=InMemoryOnboardingGateRunStore(),
        tenant_store=InMemoryTenantStore(),
        site_store=InMemorySiteStore(),
        config_store=InMemoryOnboardingConfigDraftStore(),
        audit_log=InMemoryAuditLogStore(),
        event_store=event_store,
        gate_runner=gate_runner,
    )


def _seed_connector_health(status_store: InMemoryConnectorStatusStore, now: datetime) -> None:
    for connector_name in (CONNECTOR_OPENTABLE, CONNECTOR_TOAST, CONNECTOR_XERO):
        status_store.upsert(
            ConnectorStatus(
                tenant_id="tenant-1",
                connector_name=connector_name,
                external_account_id=f"acct-{connector_name}",
                status=CONNECTOR_STATUS_HEALTHY,
                last_success_at=now,
                last_checked_at=now,
                failure_reason=None,
                secret_ref=f"secret-{connector_name}",
            )
        )


def test_cleanroom_gate_passes_and_emits_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_config(tmp_path)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    now = datetime(2026, 1, 30, 12, 0, tzinfo=timezone.utc)
    status_store = InMemoryConnectorStatusStore()
    _seed_connector_health(status_store, now)
    gate_runner = CleanroomGateRunner(
        connector_status_store=status_store,
        telegram_client=InMemoryTelegramClient(),
    )
    event_store = InMemoryEventLogStore()
    service = _build_service(gate_runner, event_store)

    result = service.run_cleanroom_gate(
        tenant_id="tenant-1",
        site_id="site-1",
        onboarding_run_id=None,
        gate_run_id="gate-1",
        actor_id=None,
        now=now,
    )

    assert result.gate_run.status == "passed"
    report = result.gate_run.report
    assert report["checks"]["connector_health"]["status"] == "passed"
    assert report["checks"]["telegram_permissions"]["status"] == "passed"
    assert report["checks"]["shift_report_to_action_hub_smoke"]["status"] == "passed"
    assert report["report_path"].startswith("/onboarding/gate/report")

    events = event_store.list_all()
    assert len(events) == 1
    assert events[0].event_type == "onboarding.gate.passed"


def test_cleanroom_gate_fails_on_missing_connectors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_config(tmp_path)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    now = datetime(2026, 1, 30, 12, 30, tzinfo=timezone.utc)
    status_store = InMemoryConnectorStatusStore()
    status_store.upsert(
        ConnectorStatus(
            tenant_id="tenant-1",
            connector_name=CONNECTOR_OPENTABLE,
            external_account_id="acct-1",
            status=CONNECTOR_STATUS_HEALTHY,
            last_success_at=now,
            last_checked_at=now,
            failure_reason=None,
            secret_ref="secret-1",
        )
    )
    gate_runner = CleanroomGateRunner(
        connector_status_store=status_store,
        telegram_client=InMemoryTelegramClient(),
    )
    event_store = InMemoryEventLogStore()
    service = _build_service(gate_runner, event_store)

    result = service.run_cleanroom_gate(
        tenant_id="tenant-1",
        site_id="site-1",
        onboarding_run_id=None,
        gate_run_id="gate-2",
        actor_id=None,
        now=now,
    )

    assert result.gate_run.status == "failed"
    assert result.gate_run.report["checks"]["connector_health"]["status"] == "failed"

    events = event_store.list_all()
    assert len(events) == 1
    assert events[0].event_type == "onboarding.gate.failed"
