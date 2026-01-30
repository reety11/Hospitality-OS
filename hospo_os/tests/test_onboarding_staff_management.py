from __future__ import annotations

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.telegram_onboarding import (
    InMemoryGroupInviteStore,
    TelegramOnboardingService,
)
from hospo_os.telegram.client import InMemoryTelegramClient


def _config_provider(_tenant_id: str, _site_id: str) -> dict:
    return {
        "telegram": {
            "invite_token_ttl_minutes": 30,
            "invite_token_single_use": True,
        }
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
        token=f"invite-{telegram_user_id}",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite(f"invite-{telegram_user_id}", telegram_user_id, hospo_user_id)


def test_invite_staff_creates_time_limited_link_and_audit() -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        hospo_user_id="hospo-admin",
        roles=("client_admin",),
        site_ids=("site-1",),
    )

    service = TelegramOnboardingService(
        identity_store=identity,
        audit_log=audit_log,
        event_store=event_log,
        telegram_client=telegram,
        config_provider=_config_provider,
        group_invite_store=invite_store,
        bot_username="hospo_bot",
    )

    result = service.handle_staff_command(
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        chat_id="admin-1",
        text="/invite_staff site-1 GM",
    )

    assert result is not None
    assert result["status"] == "created"
    token = result["invite_token"]
    invite = identity.get_invite(token)
    assert invite is not None
    assert invite.expires_at is not None
    assert invite.roles == ("gm",)

    sent = telegram.list_sent()
    assert sent
    assert f"https://t.me/hospo_bot?start={token}" in sent[-1].text

    audit_entries = [entry for entry in audit_log.list_all() if entry.action == "invite_staff"]
    assert audit_entries
    assert audit_entries[-1].status == "success"

    event_types = {entry.event_type for entry in event_log.list_all()}
    assert "onboarding.invite.created" in event_types


def test_deactivate_staff_marks_inactive_and_logs() -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        hospo_user_id="hospo-admin",
        roles=("client_admin",),
        site_ids=("site-1",),
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="staff-1",
        hospo_user_id="hospo-staff",
        roles=("gm",),
        site_ids=("site-1",),
    )

    service = TelegramOnboardingService(
        identity_store=identity,
        audit_log=audit_log,
        event_store=event_log,
        telegram_client=telegram,
        config_provider=_config_provider,
        group_invite_store=invite_store,
    )

    result = service.handle_staff_command(
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        chat_id="admin-1",
        text="/deactivate_staff staff-1",
    )

    assert result is not None
    assert result["status"] == "success"
    binding = identity.lookup_binding("tenant-1", "staff-1")
    assert binding is not None
    assert binding.active is False

    audit_entries = [entry for entry in audit_log.list_all() if entry.action == "deactivate_staff"]
    assert audit_entries
    assert audit_entries[-1].status == "success"

    event_types = {entry.event_type for entry in event_log.list_all()}
    assert "security.telegram_user.deactivated" in event_types
