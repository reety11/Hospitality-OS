from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore, InviteError
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.telegram_onboarding import (
    GroupInviteStatus,
    InMemoryGroupInviteStore,
    TelegramOnboardingService,
    build_group_confirm_callback,
    parse_start_payload,
)
from hospo_os.telegram.client import InMemoryTelegramClient


def _config_provider(tenant_id: str, site_id: str) -> dict:
    return {
        "telegram": {
            "invite_token_ttl_minutes": 60,
            "site_managers_group_id": "-1001",
            "boh_managers_group_id": None,
            "ops_leadership_group_id": "-2002",
        }
    }


def test_parse_start_payload_extracts_token() -> None:
    assert parse_start_payload("/start invite-1") == "invite-1"
    assert parse_start_payload("/start@hospo_bot invite-2") == "invite-2"
    assert parse_start_payload("/start") is None
    assert parse_start_payload("hello") is None


def test_invite_expiry_enforced() -> None:
    store = IdentityStore()
    created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.issue_invite(
        token="token-1",
        tenant_id="tenant-1",
        roles=["gm"],
        site_ids=["site-1"],
        created_by="admin",
        created_at=created_at,
        ttl_minutes=1,
    )
    with pytest.raises(InviteError):
        store.claim_invite(
            "token-1",
            "tg-1",
            "hospo-1",
            now=created_at + timedelta(minutes=2),
        )


def test_invite_single_use_enforced() -> None:
    store = IdentityStore()
    store.issue_invite(
        token="token-1",
        tenant_id="tenant-1",
        roles=["gm"],
        site_ids=["site-1"],
        created_by="admin",
    )
    store.claim_invite("token-1", "tg-1", "hospo-1")
    with pytest.raises(InviteError):
        store.claim_invite("token-1", "tg-2", "hospo-2")


def test_start_flow_sends_group_invites_and_confirms() -> None:
    identity = IdentityStore()
    identity.issue_invite(
        token="invite-1",
        tenant_id="tenant-1",
        roles=["gm"],
        site_ids=["site-1"],
        created_by="admin",
    )
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    invite_store = InMemoryGroupInviteStore()
    service = TelegramOnboardingService(
        identity_store=identity,
        audit_log=audit_log,
        event_store=event_log,
        telegram_client=telegram,
        config_provider=_config_provider,
        group_invite_store=invite_store,
    )

    result = service.handle_start(
        tenant_id="tenant-1",
        telegram_user_id="42",
        chat_id="42",
        text="/start invite-1",
    )

    assert result is not None
    assert result["status"] == "onboarded"
    binding = identity.require_binding("tenant-1", "42")
    assert binding.roles == ("gm",)

    sent_messages = telegram.list_sent()
    assert len(sent_messages) == 2
    invite_links = invite_store.list_for_user("tenant-1", "42")
    assert len(invite_links) == 2

    event_types = {entry.event_type for entry in event_log.list_all()}
    assert "onboarding.invite.claimed" in event_types
    assert "telegram.user.onboarded" in event_types

    callback_data = build_group_confirm_callback("site-1", "site_managers")
    confirm = service.handle_callback(
        tenant_id="tenant-1",
        telegram_user_id="42",
        callback_data=callback_data,
        chat_id="42",
    )
    assert confirm is not None
    assert confirm["status"] == "confirmed"
    confirmed_invites = invite_store.list_for_user("tenant-1", "42")
    assert any(invite.confirmed_at is not None for invite in confirmed_invites)


def test_callback_ignored_for_unbound_user() -> None:
    identity = IdentityStore()
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    invite_store = InMemoryGroupInviteStore()
    invite_store.record(
        GroupInviteStatus(
            tenant_id="tenant-1",
            site_id="site-1",
            telegram_user_id="ghost",
            group_type="site_managers",
            chat_id="-1001",
            invite_link="https://t.me/joinchat/ghost",
            sent_at=datetime.now(timezone.utc),
        )
    )
    service = TelegramOnboardingService(
        identity_store=identity,
        audit_log=audit_log,
        event_store=event_log,
        telegram_client=telegram,
        config_provider=_config_provider,
        group_invite_store=invite_store,
    )

    callback_data = build_group_confirm_callback("site-1", "site_managers")
    result = service.handle_callback(
        tenant_id="tenant-1",
        telegram_user_id="ghost",
        callback_data=callback_data,
        chat_id="ghost",
    )

    assert result is not None
    assert result["status"] == "ignored"
    assert result["reason"] == "unbound_user"
    invites = invite_store.list_for_user("tenant-1", "ghost")
    assert invites
    assert invites[0].confirmed_at is None
