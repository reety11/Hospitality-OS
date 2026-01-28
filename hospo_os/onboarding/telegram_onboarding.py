from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from uuid import uuid4

from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, InviteError, UserBinding
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

START_COMMAND = "/start"
NOT_ONBOARDED_MESSAGE = "Not onboarded — ask your manager for an invite link"
GROUP_CONFIRM_PREFIX = "onboarding:group_joined"

GroupConfigProvider = Callable[[str, str], Mapping[str, Any]]


@dataclass(frozen=True)
class GroupInviteStatus:
    tenant_id: str
    site_id: str
    telegram_user_id: str
    group_type: str
    chat_id: str
    invite_link: str
    sent_at: datetime
    confirmed_at: datetime | None = None


class GroupInviteStore:
    def record(self, invite: GroupInviteStatus) -> GroupInviteStatus:
        raise NotImplementedError

    def confirm(
        self,
        *,
        tenant_id: str,
        site_id: str,
        telegram_user_id: str,
        group_type: str,
        confirmed_at: datetime,
    ) -> GroupInviteStatus | None:
        raise NotImplementedError

    def list_for_user(self, tenant_id: str, telegram_user_id: str) -> list[GroupInviteStatus]:
        raise NotImplementedError


class InMemoryGroupInviteStore(GroupInviteStore):
    def __init__(self) -> None:
        self._invites: dict[tuple[str, str, str, str], GroupInviteStatus] = {}

    def record(self, invite: GroupInviteStatus) -> GroupInviteStatus:
        key = (invite.tenant_id, invite.site_id, invite.telegram_user_id, invite.group_type)
        existing = self._invites.get(key)
        if existing:
            return existing
        self._invites[key] = invite
        return invite

    def confirm(
        self,
        *,
        tenant_id: str,
        site_id: str,
        telegram_user_id: str,
        group_type: str,
        confirmed_at: datetime,
    ) -> GroupInviteStatus | None:
        key = (tenant_id, site_id, telegram_user_id, group_type)
        invite = self._invites.get(key)
        if not invite:
            return None
        if invite.confirmed_at:
            return invite
        updated = replace(invite, confirmed_at=confirmed_at)
        self._invites[key] = updated
        return updated

    def list_for_user(self, tenant_id: str, telegram_user_id: str) -> list[GroupInviteStatus]:
        return [
            invite
            for invite in self._invites.values()
            if invite.tenant_id == tenant_id and invite.telegram_user_id == telegram_user_id
        ]


def parse_start_payload(text: str | None) -> str | None:
    if not text:
        return None
    trimmed = text.strip()
    if not trimmed.startswith(START_COMMAND):
        return None
    parts = trimmed.split(maxsplit=1)
    if len(parts) < 2:
        return None
    payload = parts[1].strip()
    return payload or None


def is_start_command(text: str | None) -> bool:
    if not text:
        return False
    trimmed = text.strip()
    if not trimmed.startswith(START_COMMAND):
        return False
    command = trimmed.split(maxsplit=1)[0].split("@", 1)[0].lower()
    return command == START_COMMAND


def build_group_confirm_callback(site_id: str, group_type: str) -> str:
    return f"{GROUP_CONFIRM_PREFIX}|{site_id}|{group_type}"


def parse_group_confirm_callback(callback_data: str | None) -> tuple[str, str] | None:
    if not callback_data:
        return None
    if not callback_data.startswith(GROUP_CONFIRM_PREFIX + "|"):
        return None
    parts = callback_data.split("|", 2)
    if len(parts) != 3:
        return None
    _prefix, site_id, group_type = parts
    if not site_id or not group_type:
        return None
    return site_id, group_type


class TelegramOnboardingService:
    def __init__(
        self,
        *,
        identity_store: IdentityStore,
        audit_log: AuditLogStore,
        event_store: EventLogStore | None,
        telegram_client: TelegramClient,
        config_provider: GroupConfigProvider,
        group_invite_store: GroupInviteStore,
    ) -> None:
        self._identity_store = identity_store
        self._audit_log = audit_log
        self._event_store = event_store
        self._telegram = telegram_client
        self._config_provider = config_provider
        self._group_invites = group_invite_store

    def handle_start(
        self,
        *,
        tenant_id: str,
        telegram_user_id: str | None,
        chat_id: str | None,
        text: str | None,
    ) -> dict[str, Any] | None:
        token = parse_start_payload(text)
        if token is None:
            if is_start_command(text):
                if telegram_user_id:
                    self._send_not_onboarded(telegram_user_id)
                    self._log_audit(
                        tenant_id=tenant_id,
                        site_id=None,
                        actor_id=telegram_user_id,
                        action="onboarding_invite_claim",
                        status="denied",
                        message="Invite token missing",
                        payload={"reason": "missing_payload"},
                    )
                return {"status": "denied", "reason": "missing_invite"}
            return None
        if not telegram_user_id:
            return {"status": "ignored", "reason": "missing_user"}

        invite = self._identity_store.get_invite(token)
        if not invite:
            self._send_not_onboarded(telegram_user_id)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=telegram_user_id,
                action="onboarding_invite_claim",
                status="denied",
                message="Invite token not found",
                payload={"token": token, "reason": "missing"},
            )
            return {"status": "denied", "reason": "missing_invite"}

        if invite.tenant_id != tenant_id:
            self._send_not_onboarded(telegram_user_id)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=telegram_user_id,
                action="onboarding_invite_claim",
                status="denied",
                message="Invite tenant mismatch",
                payload={"token": token, "reason": "tenant_mismatch"},
            )
            return {"status": "denied", "reason": "tenant_mismatch"}

        ttl_minutes = self._resolve_invite_ttl(invite.site_ids, tenant_id)
        resolved_hospo_user_id = invite.hospo_user_id or f"{invite.tenant_id}:{telegram_user_id}"
        try:
            binding = self._identity_store.claim_invite(
                token,
                telegram_user_id,
                resolved_hospo_user_id,
                ttl_minutes=ttl_minutes,
            )
        except InviteError:
            self._send_not_onboarded(telegram_user_id)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=telegram_user_id,
                action="onboarding_invite_claim",
                status="denied",
                message="Invite token invalid",
                payload={"token": token, "reason": "invalid"},
            )
            return {"status": "denied", "reason": "invalid_invite"}

        self._emit_claim_events(invite_token=token, binding=binding)
        self._log_audit(
            tenant_id=binding.tenant_id,
            site_id=_primary_site(binding.site_ids),
            actor_id=binding.hospo_user_id,
            action="onboarding_invite_claim",
            status="success",
            message="Invite claimed",
            payload={
                "token": token,
                "telegram_user_id": binding.telegram_user_id,
                "hospo_user_id": binding.hospo_user_id,
                "roles": list(binding.roles),
                "site_ids": list(binding.site_ids),
            },
        )
        invite_results = self._send_group_invites(binding=binding, chat_id=chat_id)
        return {
            "status": "onboarded",
            "telegram_user_id": binding.telegram_user_id,
            "hospo_user_id": binding.hospo_user_id,
            "roles": list(binding.roles),
            "site_ids": list(binding.site_ids),
            "group_invites": invite_results,
        }

    def handle_callback(
        self,
        *,
        tenant_id: str,
        telegram_user_id: str | None,
        callback_data: str | None,
        chat_id: str | None,
    ) -> dict[str, Any] | None:
        parsed = parse_group_confirm_callback(callback_data)
        if not parsed:
            return None
        if not telegram_user_id:
            return {"status": "ignored", "reason": "missing_user"}
        site_id, group_type = parsed
        confirmed_at = datetime.now(timezone.utc)
        confirmed = self._group_invites.confirm(
            tenant_id=tenant_id,
            site_id=site_id,
            telegram_user_id=telegram_user_id,
            group_type=group_type,
            confirmed_at=confirmed_at,
        )
        if not confirmed:
            return {"status": "not_found", "site_id": site_id, "group_type": group_type}
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=telegram_user_id,
            action="onboarding_group_confirmed",
            status="success",
            message="Group join confirmed",
            payload={
                "group_type": group_type,
                "chat_id": confirmed.chat_id,
                "invite_link": confirmed.invite_link,
            },
        )
        self._telegram.send_message(
            chat_id=chat_id or telegram_user_id,
            text=f"Confirmed joined {group_type.replace('_', ' ')} group for site {site_id}.",
        )
        return {"status": "confirmed", "site_id": site_id, "group_type": group_type}

    def _resolve_invite_ttl(self, site_ids: tuple[str, ...], tenant_id: str) -> int | None:
        site_id = _primary_site(site_ids)
        if not site_id:
            return None
        try:
            config = self._config_provider(tenant_id, site_id)
        except Exception:
            return None
        telegram = config.get("telegram") if isinstance(config.get("telegram"), Mapping) else {}
        ttl = telegram.get("invite_token_ttl_minutes")
        if isinstance(ttl, int):
            return ttl
        if isinstance(ttl, str) and ttl.isdigit():
            return int(ttl)
        return None

    def _send_group_invites(
        self,
        *,
        binding: UserBinding,
        chat_id: str | None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for site_id in binding.site_ids or ():
            group_targets = _group_targets(self._config_provider, binding.tenant_id, site_id)
            for group_type, chat_id_value, label in group_targets:
                invite_link = self._telegram.create_chat_invite_link(chat_id=chat_id_value)
                status = GroupInviteStatus(
                    tenant_id=binding.tenant_id,
                    site_id=site_id,
                    telegram_user_id=binding.telegram_user_id,
                    group_type=group_type,
                    chat_id=chat_id_value,
                    invite_link=invite_link,
                    sent_at=datetime.now(timezone.utc),
                )
                recorded = self._group_invites.record(status)
                buttons = [
                    [
                        TelegramInlineButton(
                            text="I've joined",
                            callback_data=build_group_confirm_callback(site_id, group_type),
                        )
                    ]
                ]
                message = self._telegram.send_message(
                    chat_id=chat_id or binding.telegram_user_id,
                    text=f"Join the {label} group for site {site_id}: {invite_link}",
                    reply_markup=buttons,
                )
                self._log_audit(
                    tenant_id=binding.tenant_id,
                    site_id=site_id,
                    actor_id=binding.hospo_user_id,
                    action="onboarding_group_invite_sent",
                    status="success",
                    message=None,
                    payload={
                        "group_type": group_type,
                        "chat_id": chat_id_value,
                        "invite_link": invite_link,
                        "message_id": message.message_id,
                    },
                )
                results.append(
                    {
                        "site_id": site_id,
                        "group_type": group_type,
                        "chat_id": chat_id_value,
                        "invite_link": recorded.invite_link,
                    }
                )
        return results

    def _send_not_onboarded(self, telegram_user_id: str) -> None:
        self._telegram.send_message(chat_id=telegram_user_id, text=NOT_ONBOARDED_MESSAGE)

    def _emit_claim_events(self, *, invite_token: str, binding: UserBinding) -> None:
        if not self._event_store:
            return
        now = datetime.now(timezone.utc)
        site_id = _primary_site(binding.site_ids)
        invite_event = EventLogEntry(
            event_id=str(uuid4()),
            event_type="onboarding.invite.claimed",
            occurred_at=now,
            received_at=now,
            tenant_id=binding.tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=invite_token,
            correlation_id=None,
            idempotency_key=f"{binding.tenant_id}:{invite_token}:invite_claimed",
            payload={
                "invite_token": invite_token,
                "telegram_user_id": binding.telegram_user_id,
                "hospo_user_id": binding.hospo_user_id,
                "roles": list(binding.roles),
                "site_ids": list(binding.site_ids),
            },
        )
        self._event_store.record(invite_event)
        onboarded_event = EventLogEntry(
            event_id=str(uuid4()),
            event_type="telegram.user.onboarded",
            occurred_at=now,
            received_at=now,
            tenant_id=binding.tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=binding.telegram_user_id,
            correlation_id=None,
            idempotency_key=f"{binding.tenant_id}:{binding.telegram_user_id}:user_onboarded",
            payload={
                "telegram_user_id": binding.telegram_user_id,
                "hospo_user_id": binding.hospo_user_id,
                "roles": list(binding.roles),
                "site_ids": list(binding.site_ids),
            },
        )
        self._event_store.record(onboarded_event)

    def _log_audit(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        action: str,
        status: str,
        message: str | None,
        payload: Mapping[str, Any],
    ) -> None:
        entry = AuditLogEntry(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action=action,
            status=status,
            message=message,
            created_at=datetime.now(timezone.utc),
            payload=payload,
        )
        self._audit_log.log(entry)


def _primary_site(site_ids: tuple[str, ...]) -> str | None:
    return site_ids[0] if site_ids else None


def _group_targets(
    config_provider: GroupConfigProvider,
    tenant_id: str,
    site_id: str,
) -> list[tuple[str, str, str]]:
    try:
        config = config_provider(tenant_id, site_id)
    except Exception:
        return []
    telegram = config.get("telegram") if isinstance(config.get("telegram"), Mapping) else {}
    mapping = {
        "site_managers": ("site_managers_group_id", "site managers"),
        "boh_managers": ("boh_managers_group_id", "boh managers"),
        "ops_leadership": ("ops_leadership_group_id", "ops leadership"),
    }
    targets: list[tuple[str, str, str]] = []
    for group_type, (field, label) in mapping.items():
        value = telegram.get(field)
        if value is None:
            continue
        chat_id = str(value).strip()
        if not chat_id:
            continue
        targets.append((group_type, chat_id, label))
    return targets
