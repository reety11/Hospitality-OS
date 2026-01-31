from __future__ import annotations

import pytest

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


@pytest.fixture()
def claim_invite():
    def _claim(
        identity: IdentityStore,
        *,
        tenant_id: str,
        telegram_user_id: str,
        hospo_user_id: str,
        roles: tuple[str, ...],
        site_ids: tuple[str, ...],
        token: str | None = None,
    ) -> str:
        invite_token = token or f"invite-{telegram_user_id}"
        identity.issue_invite(
            token=invite_token,
            tenant_id=tenant_id,
            roles=roles,
            site_ids=site_ids,
            created_by="system",
        )
        identity.claim_invite(invite_token, telegram_user_id, hospo_user_id)
        return invite_token

    return _claim


def test_invite_staff_creates_time_limited_link_and_audit(claim_invite) -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    claim_invite(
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


def test_deactivate_user_marks_inactive_and_logs(claim_invite) -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    claim_invite(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        hospo_user_id="hospo-admin",
        roles=("client_admin",),
        site_ids=("site-1",),
    )
    claim_invite(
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
        text="/deactivate_user staff-1",
    )

    assert result is not None
    assert result["status"] == "success"
    binding = identity.lookup_binding("tenant-1", "staff-1")
    assert binding is not None
    assert binding.active is False

    audit_entries = [entry for entry in audit_log.list_all() if entry.action == "deactivate_user"]
    assert audit_entries
    assert audit_entries[-1].status == "success"

    event_types = {entry.event_type for entry in event_log.list_all()}
    assert "security.telegram_user.deactivated" in event_types


def test_revoke_invite_revokes_unclaimed_and_logs(claim_invite) -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    claim_invite(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        hospo_user_id="hospo-admin",
        roles=("client_admin",),
        site_ids=("site-1",),
    )
    identity.issue_invite(
        token="staff-invite",
        tenant_id="tenant-1",
        roles=("gm",),
        site_ids=("site-1",),
        created_by="hospo-admin",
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
        text="/revoke_invite staff-invite",
    )

    assert result is not None
    assert result["status"] == "revoked"
    invite = identity.get_invite("staff-invite")
    assert invite is not None
    assert invite.revoked is True

    audit_entries = [entry for entry in audit_log.list_all() if entry.action == "revoke_invite"]
    assert audit_entries
    assert audit_entries[-1].status == "success"

    event_types = {entry.event_type for entry in event_log.list_all()}
    assert "onboarding.invite.revoked" in event_types


def test_revoke_invite_denied_when_claimed(claim_invite) -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    claim_invite(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="admin-1",
        hospo_user_id="hospo-admin",
        roles=("client_admin",),
        site_ids=("site-1",),
    )
    identity.issue_invite(
        token="claimed-invite",
        tenant_id="tenant-1",
        roles=("gm",),
        site_ids=("site-1",),
        created_by="hospo-admin",
    )
    identity.claim_invite("claimed-invite", "staff-1", "hospo-staff")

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
        text="/revoke_invite claimed-invite",
    )

    assert result is not None
    assert result["status"] == "denied"
    assert result["reason"] == "already_claimed"
    invite = identity.get_invite("claimed-invite")
    assert invite is not None
    assert invite.revoked is False


def test_staff_commands_denied_for_non_admin(claim_invite) -> None:
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()
    invite_store = InMemoryGroupInviteStore()

    claim_invite(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="staff-1",
        hospo_user_id="hospo-staff",
        roles=("staff",),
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

    invite_result = service.handle_staff_command(
        tenant_id="tenant-1",
        telegram_user_id="staff-1",
        chat_id="staff-1",
        text="/invite_staff site-1 GM",
    )
    revoke_result = service.handle_staff_command(
        tenant_id="tenant-1",
        telegram_user_id="staff-1",
        chat_id="staff-1",
        text="/revoke_invite some-token",
    )
    deactivate_result = service.handle_staff_command(
        tenant_id="tenant-1",
        telegram_user_id="staff-1",
        chat_id="staff-1",
        text="/deactivate_user staff-1",
    )

    assert invite_result is not None
    assert invite_result["status"] == "denied"
    assert invite_result["reason"] == "rbac"
    assert revoke_result is not None
    assert revoke_result["status"] == "denied"
    assert revoke_result["reason"] == "rbac"
    assert deactivate_result is not None
    assert deactivate_result["status"] == "denied"
    assert deactivate_result["reason"] == "rbac"
