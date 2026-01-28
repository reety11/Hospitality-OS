from __future__ import annotations

import json
from pathlib import Path

import pytest

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.telegram_onboarding import (
    InMemoryGroupInviteStore,
    TelegramOnboardingService,
)
from hospo_os.telegram.client import InMemoryTelegramClient


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _minimal_site_config(site_id: str) -> dict:
    return {
        "config_version": "0.9",
        "site_id": site_id,
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
    }


def _seed_identity(
    identity: IdentityStore,
    *,
    tenant_id: str,
    telegram_user_id: str,
    hospo_user_id: str,
    roles: tuple[str, ...],
    site_ids: tuple[str, ...],
) -> None:
    identity.issue_invite(
        token="invite-token",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite("invite-token", telegram_user_id, hospo_user_id)


def test_bind_site_group_updates_config_and_emits_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(site_path, _minimal_site_config("site-1"))
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    service = TelegramOnboardingService(
        identity_store=identity,
        audit_log=audit_log,
        event_store=event_log,
        telegram_client=telegram,
        config_provider=lambda _tenant_id, _site_id: {},
        group_invite_store=InMemoryGroupInviteStore(),
    )

    result = service.handle_bind_site_group_command(
        tenant_id="tenant-1",
        chat_id="-100",
        chat_type="group",
        from_id="42",
        message_id="1001",
        text="/bind_site_group site-1 site_managers",
    )

    assert result is not None
    assert result["status"] == "bound"
    assert result["group_type"] == "site_managers"

    updated = json.loads(site_path.read_text())
    telegram_cfg = updated["agents"]["onboarding"]["telegram"]
    assert telegram_cfg["site_managers_group_id"] == "-100"
    assert telegram_cfg["bind_status"] == "bound"

    assert telegram.list_pins()
    assert telegram.list_unpins()
    assert telegram.list_deletes()

    event_types = {entry.event_type for entry in event_log.list_all()}
    assert "telegram.group.bound" in event_types


def test_bind_site_group_denied_for_unapproved_role(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(site_path, _minimal_site_config("site-1"))
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("Head Chef",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    service = TelegramOnboardingService(
        identity_store=identity,
        audit_log=audit_log,
        event_store=event_log,
        telegram_client=telegram,
        config_provider=lambda _tenant_id, _site_id: {},
        group_invite_store=InMemoryGroupInviteStore(),
    )

    result = service.handle_bind_site_group_command(
        tenant_id="tenant-1",
        chat_id="-100",
        chat_type="group",
        from_id="42",
        message_id="1002",
        text="/bind_site_group site-1 site_managers",
    )

    assert result is not None
    assert result["status"] == "denied"
    updated = json.loads(site_path.read_text())
    assert "agents" not in updated or "onboarding" not in updated.get("agents", {})
