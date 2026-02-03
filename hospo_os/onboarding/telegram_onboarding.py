from __future__ import annotations

import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from uuid import uuid4

from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import (
    IdentityStore,
    InviteError,
    InviteToken,
    UnboundUserError,
    UserBinding,
)
from hospo_os.auth.rbac import (
    RBACError,
    UserContext,
    assert_role_allowed,
    normalize_role,
)
from hospo_os.config.loader import ConfigValidationError
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.onboarding.config import update_site_onboarding_telegram_binding
from hospo_os.onboarding.state_machine import build_group_binding_idempotency_key
from hospo_os.onboarding.xero_mapping import XeroMappingService
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

START_COMMAND = "/start"
INVITE_STAFF_COMMAND = "/invite_staff"
REVOKE_INVITE_COMMAND = "/revoke_invite"
DEACTIVATE_USER_COMMAND = "/deactivate_user"
DEACTIVATE_STAFF_COMMAND = "/deactivate_staff"
DEFAULT_BOT_USERNAME = "hospo_bot"
NOT_ONBOARDED_MESSAGE = "Not onboarded — ask your manager for an invite link"
GROUP_CONFIRM_PREFIX = "onboarding:group_joined"
BIND_SITE_GROUP_COMMAND = "/bind_site_group"
GROUP_CHAT_TYPES = {"group", "supergroup"}
SITE_GROUP_FIELDS = {
    "site_managers": ("site_managers_group_id", "site managers"),
    "boh_managers": ("boh_managers_group_id", "boh managers"),
    "ops_leadership": ("ops_leadership_group_id", "ops leadership"),
}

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


def _parse_staff_command(text: str | None) -> tuple[str, list[str]] | None:
    if not text:
        return None
    parts = text.strip().split()
    if not parts:
        return None
    command = parts[0].split("@", 1)[0].lower()
    if command == DEACTIVATE_STAFF_COMMAND:
        command = DEACTIVATE_USER_COMMAND
    if command not in {INVITE_STAFF_COMMAND, REVOKE_INVITE_COMMAND, DEACTIVATE_USER_COMMAND}:
        return None
    return command, parts[1:]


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


class BindSiteGroupCommandError(RuntimeError):
    pass


def _parse_bind_site_group_command(text: str | None) -> tuple[str, str] | None:
    if not text:
        return None
    parts = text.strip().split()
    if not parts:
        return None
    command = parts[0].split("@", 1)[0].lower()
    if command != BIND_SITE_GROUP_COMMAND:
        return None
    if len(parts) < 3:
        raise BindSiteGroupCommandError("Usage: /bind_site_group <site_id> <group_type>")
    site_id = parts[1].strip()
    group_type = " ".join(parts[2:]).strip()
    if not site_id or not group_type:
        raise BindSiteGroupCommandError("Usage: /bind_site_group <site_id> <group_type>")
    normalized = group_type.replace(" ", "_").lower()
    return site_id, normalized


def _is_group_chat(chat_type: str | None) -> bool:
    return chat_type in GROUP_CHAT_TYPES


def _validate_group_permissions(
    telegram_client: TelegramClient,
    chat_id: str,
) -> tuple[dict[str, bool], dict[str, str]]:
    checks = {"post": False, "edit": False, "pin": False, "unpin": False, "delete": False}
    errors: dict[str, str] = {}
    message_id = None
    try:
        outbound = telegram_client.send_message(
            chat_id=chat_id,
            text="Onboarding permission check.",
        )
        checks["post"] = True
        message_id = outbound.message_id
    except Exception as exc:  # noqa: BLE001 - surface permission failures
        errors["post"] = str(exc)
        return checks, errors
    try:
        telegram_client.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text="Onboarding permission check (edited).",
        )
        checks["edit"] = True
    except Exception as exc:  # noqa: BLE001
        errors["edit"] = str(exc)
    pin = getattr(telegram_client, "pin_message", None)
    if callable(pin):
        try:
            if pin(chat_id=chat_id, message_id=message_id):
                checks["pin"] = True
            else:
                errors["pin"] = "Pin failed"
        except Exception as exc:  # noqa: BLE001
            errors["pin"] = str(exc)
    else:
        errors["pin"] = "Pin unsupported"
    unpin = getattr(telegram_client, "unpin_message", None)
    if callable(unpin):
        try:
            if unpin(chat_id=chat_id, message_id=message_id):
                checks["unpin"] = True
            else:
                errors["unpin"] = "Unpin failed"
        except Exception as exc:  # noqa: BLE001
            errors["unpin"] = str(exc)
    else:
        errors["unpin"] = "Unpin unsupported"
    delete = getattr(telegram_client, "delete_message", None)
    if callable(delete):
        try:
            if delete(chat_id=chat_id, message_id=message_id):
                checks["delete"] = True
            else:
                errors["delete"] = "Delete failed"
        except Exception as exc:  # noqa: BLE001
            errors["delete"] = str(exc)
    else:
        errors["delete"] = "Delete unsupported"
    return checks, errors


def validate_group_permissions(
    telegram_client: TelegramClient,
    chat_id: str,
) -> tuple[dict[str, bool], dict[str, str]]:
    return _validate_group_permissions(telegram_client, chat_id)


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
        bot_username: str | None = None,
        xero_mapping_service: XeroMappingService | None = None,
    ) -> None:
        self._identity_store = identity_store
        self._audit_log = audit_log
        self._event_store = event_store
        self._telegram = telegram_client
        self._config_provider = config_provider
        self._group_invites = group_invite_store
        self._xero_mapping = xero_mapping_service
        self._bot_username = bot_username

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
        if not invite_results:
            sites = ", ".join(binding.site_ids) if binding.site_ids else "your site"
            self._telegram.send_message(
                chat_id=chat_id or binding.telegram_user_id,
                text=f"You're onboarded for {sites}.",
            )
        return {
            "status": "onboarded",
            "telegram_user_id": binding.telegram_user_id,
            "hospo_user_id": binding.hospo_user_id,
            "roles": list(binding.roles),
            "site_ids": list(binding.site_ids),
            "group_invites": invite_results,
        }

    def handle_staff_command(
        self,
        *,
        tenant_id: str,
        telegram_user_id: str | None,
        chat_id: str | None,
        text: str | None,
    ) -> dict[str, Any] | None:
        parsed = _parse_staff_command(text)
        if not parsed:
            return None
        command, args = parsed
        if not telegram_user_id:
            return {"command": command.lstrip("/"), "status": "ignored", "reason": "missing_user"}

        try:
            binding = self._identity_store.require_binding(tenant_id, telegram_user_id)
        except UnboundUserError:
            self._send_not_onboarded(telegram_user_id)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=telegram_user_id,
                action=command.lstrip("/"),
                status="denied",
                message="User is not onboarded",
                payload={"command": command, "reason": "unbound_user"},
            )
            return {"command": command.lstrip("/"), "status": "denied", "reason": "unbound_user"}

        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )

        if command == INVITE_STAFF_COMMAND:
            return self._handle_invite_staff(
                tenant_id=tenant_id,
                binding=binding,
                user=user,
                chat_id=chat_id or telegram_user_id,
                args=args,
                raw_text=text or "",
            )
        if command == REVOKE_INVITE_COMMAND:
            return self._handle_revoke_invite(
                tenant_id=tenant_id,
                binding=binding,
                user=user,
                chat_id=chat_id or telegram_user_id,
                args=args,
                raw_text=text or "",
            )
        if command == DEACTIVATE_USER_COMMAND:
            return self._handle_deactivate_user(
                tenant_id=tenant_id,
                binding=binding,
                user=user,
                chat_id=chat_id or telegram_user_id,
                args=args,
                raw_text=text or "",
            )
        return None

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
            if self._xero_mapping is None:
                return None
            return self._xero_mapping.handle_callback(
                tenant_id=tenant_id,
                telegram_user_id=telegram_user_id,
                callback_data=callback_data,
                chat_id=chat_id,
            )
        if not telegram_user_id:
            return {"status": "ignored", "reason": "missing_user"}
        try:
            self._identity_store.require_binding(tenant_id, telegram_user_id)
        except UnboundUserError:
            return {"status": "ignored", "reason": "unbound_user"}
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

    def handle_bind_site_group_command(
        self,
        *,
        tenant_id: str,
        chat_id: str | None,
        chat_type: str | None,
        from_id: str | None,
        message_id: str | None,
        text: str | None,
    ) -> dict[str, Any] | None:
        try:
            parsed = _parse_bind_site_group_command(text)
        except BindSiteGroupCommandError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=from_id,
                action="bind_site_group",
                status="denied",
                message=str(exc),
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "text": text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "bind_site_group", "status": "denied", "reason": "invalid_command"}
        if parsed is None:
            return None

        site_id, group_type = parsed
        if group_type not in SITE_GROUP_FIELDS:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=from_id,
                action="bind_site_group",
                status="denied",
                message="Invalid group_type",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "invalid_group_type",
                },
            )
            return {
                "command": "bind_site_group",
                "status": "denied",
                "reason": "invalid_group_type",
            }

        if not chat_id or not _is_group_chat(chat_type):
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=from_id,
                action="bind_site_group",
                status="denied",
                message="Bind requires a group chat",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "not_group_chat",
                },
            )
            return {"command": "bind_site_group", "status": "denied", "reason": "not_group_chat"}

        if not from_id:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=None,
                action="bind_site_group",
                status="denied",
                message="Missing Telegram user id",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "missing_actor",
                },
            )
            return {"command": "bind_site_group", "status": "denied", "reason": "missing_actor"}

        try:
            binding = self._identity_store.require_binding(tenant_id, from_id)
        except UnboundUserError:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=from_id,
                action="bind_site_group",
                status="denied",
                message="User is not onboarded",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "unbound_user",
                },
            )
            return {"command": "bind_site_group", "status": "denied", "reason": "unbound_user"}

        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )
        try:
            assert_role_allowed("bind_site_group", user)
        except RBACError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="bind_site_group",
                status="denied",
                message=str(exc),
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "rbac",
                },
            )
            return {"command": "bind_site_group", "status": "denied", "reason": "rbac"}

        if binding.site_ids and site_id not in binding.site_ids:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="bind_site_group",
                status="denied",
                message="User lacks site scope",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "site_scope",
                },
            )
            return {"command": "bind_site_group", "status": "denied", "reason": "site_scope"}

        if not self._telegram:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="bind_site_group",
                status="denied",
                message="Telegram client unavailable",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "missing_telegram_client",
                },
            )
            return {
                "command": "bind_site_group",
                "status": "denied",
                "reason": "missing_telegram_client",
            }

        permission_checks, permission_errors = _validate_group_permissions(self._telegram, chat_id)
        permissions_ok = all(permission_checks.values())
        bind_status = None
        if group_type == "site_managers":
            bind_status = "bound" if permissions_ok else "needs_attention"

        try:
            _updated_config, updated = update_site_onboarding_telegram_binding(
                tenant_id=tenant_id,
                site_id=site_id,
                group_type=group_type,
                chat_id=chat_id,
                bind_status=bind_status,
            )
        except ConfigValidationError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="bind_site_group",
                status="failed",
                message=str(exc),
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "group_type": group_type,
                    "reason": "config_error",
                },
            )
            return {
                "command": "bind_site_group",
                "status": "failed",
                "reason": "config_error",
            }

        self._emit_group_bound_event(
            tenant_id=tenant_id,
            site_id=site_id,
            group_type=group_type,
            chat_id=chat_id,
            actor_id=binding.hospo_user_id,
            permissions=permission_checks,
            errors=permission_errors,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=binding.hospo_user_id,
            action="bind_site_group",
            status="success" if permissions_ok else "needs_attention",
            message="Site group bound",
            payload={
                "provider": "telegram",
                "chat_id": chat_id,
                "chat_type": chat_type,
                "message_id": message_id,
                "group_type": group_type,
                "permissions": permission_checks,
                "permission_errors": permission_errors,
                "bind_status": bind_status,
                "updated": updated,
            },
        )
        return {
            "command": "bind_site_group",
            "status": "bound" if permissions_ok else "needs_attention",
            "tenant_id": tenant_id,
            "site_id": site_id,
            "group_type": group_type,
            "chat_id": chat_id,
            "permissions": permission_checks,
            "permission_errors": permission_errors,
            "bind_status": bind_status,
            "updated": updated,
        }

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

    def _resolve_invite_settings(self, tenant_id: str, site_id: str) -> tuple[int | None, bool]:
        try:
            config = self._config_provider(tenant_id, site_id)
        except Exception:
            return None, True
        telegram = config.get("telegram") if isinstance(config.get("telegram"), Mapping) else {}
        ttl = telegram.get("invite_token_ttl_minutes")
        resolved_ttl: int | None
        if isinstance(ttl, int):
            resolved_ttl = ttl
        elif isinstance(ttl, str) and ttl.isdigit():
            resolved_ttl = int(ttl)
        else:
            resolved_ttl = None
        single_use_raw = telegram.get("invite_token_single_use", True)
        resolved_single_use = bool(single_use_raw)
        return resolved_ttl, resolved_single_use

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

    def _build_invite_link(self, token: str) -> str:
        bot_username = self._bot_username or DEFAULT_BOT_USERNAME
        return f"https://t.me/{bot_username}?start={token}"

    def _handle_invite_staff(
        self,
        *,
        tenant_id: str,
        binding: UserBinding,
        user: UserContext,
        chat_id: str,
        args: list[str],
        raw_text: str,
    ) -> dict[str, Any]:
        try:
            assert_role_allowed("invite_staff", user)
        except RBACError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="invite_staff",
                status="denied",
                message=str(exc),
                payload={"command": INVITE_STAFF_COMMAND, "text": raw_text, "reason": "rbac"},
            )
            return {"command": "invite_staff", "status": "denied", "reason": "rbac"}

        if len(args) < 2:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Usage: /invite_staff <site_id> <role>",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="invite_staff",
                status="denied",
                message="Missing site or role",
                payload={
                    "command": INVITE_STAFF_COMMAND,
                    "text": raw_text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "invite_staff", "status": "denied", "reason": "invalid_command"}

        site_id = args[0].strip()
        role = " ".join(args[1:]).strip()
        if not site_id or not role:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Usage: /invite_staff <site_id> <role>",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id or None,
                actor_id=binding.hospo_user_id,
                action="invite_staff",
                status="denied",
                message="Missing site or role",
                payload={
                    "command": INVITE_STAFF_COMMAND,
                    "text": raw_text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "invite_staff", "status": "denied", "reason": "invalid_command"}

        if binding.site_ids and site_id not in binding.site_ids:
            self._telegram.send_message(
                chat_id=chat_id,
                text=f"You do not have access to site {site_id}.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="invite_staff",
                status="denied",
                message="User lacks site scope",
                payload={
                    "command": INVITE_STAFF_COMMAND,
                    "site_id": site_id,
                    "role": role,
                    "reason": "site_scope",
                },
            )
            return {"command": "invite_staff", "status": "denied", "reason": "site_scope"}

        ttl_minutes, single_use = self._resolve_invite_settings(tenant_id, site_id)
        token = secrets.token_urlsafe(16)
        invite = self._identity_store.issue_invite(
            token=token,
            tenant_id=tenant_id,
            roles=[normalize_role(role)],
            site_ids=[site_id],
            created_by=binding.hospo_user_id,
            ttl_minutes=ttl_minutes,
            single_use=single_use,
        )
        invite_link = self._build_invite_link(invite.token)
        expires_at = invite.expires_at.isoformat() if invite.expires_at else "never"
        self._telegram.send_message(
            chat_id=chat_id,
            text=(
                "Staff invite created.\n"
                f"Site: {site_id}\n"
                f"Role: {role}\n"
                f"Expires: {expires_at}\n"
                f"Link: {invite_link}\n"
                "Share this link with the staff member to onboard."
            ),
        )
        self._emit_invite_created_event(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=binding.hospo_user_id,
            invite=invite,
            invite_link=invite_link,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=binding.hospo_user_id,
            action="invite_staff",
            status="success",
            message="Invite created",
            payload={
                "invite_token": invite.token,
                "invite_link": invite_link,
                "role": role,
                "roles": list(invite.roles),
                "site_ids": list(invite.site_ids),
                "expires_at": expires_at,
                "single_use": invite.single_use,
            },
        )
        return {
            "command": "invite_staff",
            "status": "created",
            "invite_token": invite.token,
            "invite_link": invite_link,
            "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
            "site_id": site_id,
            "role": role,
        }

    def _handle_revoke_invite(
        self,
        *,
        tenant_id: str,
        binding: UserBinding,
        user: UserContext,
        chat_id: str,
        args: list[str],
        raw_text: str,
    ) -> dict[str, Any]:
        try:
            assert_role_allowed("revoke_invite", user)
        except RBACError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="revoke_invite",
                status="denied",
                message=str(exc),
                payload={"command": REVOKE_INVITE_COMMAND, "text": raw_text, "reason": "rbac"},
            )
            return {"command": "revoke_invite", "status": "denied", "reason": "rbac"}

        if not args:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Usage: /revoke_invite <invite_token>",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="revoke_invite",
                status="denied",
                message="Missing invite token",
                payload={
                    "command": REVOKE_INVITE_COMMAND,
                    "text": raw_text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "revoke_invite", "status": "denied", "reason": "invalid_command"}

        invite_token = " ".join(args).strip()
        if not invite_token:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Usage: /revoke_invite <invite_token>",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="revoke_invite",
                status="denied",
                message="Missing invite token",
                payload={
                    "command": REVOKE_INVITE_COMMAND,
                    "text": raw_text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "revoke_invite", "status": "denied", "reason": "invalid_command"}

        invite = self._identity_store.get_invite(invite_token)
        if not invite or invite.tenant_id != tenant_id:
            self._telegram.send_message(chat_id=chat_id, text="Invite token not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="revoke_invite",
                status="denied",
                message="Invite token not found",
                payload={
                    "command": REVOKE_INVITE_COMMAND,
                    "invite_token": invite_token,
                    "reason": "missing_invite",
                },
            )
            return {"command": "revoke_invite", "status": "denied", "reason": "missing_invite"}

        if binding.site_ids and invite.site_ids:
            if not set(binding.site_ids).intersection(invite.site_ids):
                self._telegram.send_message(
                    chat_id=chat_id,
                    text="You do not have access to that invite.",
                )
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=_primary_site(invite.site_ids),
                    actor_id=binding.hospo_user_id,
                    action="revoke_invite",
                    status="denied",
                    message="User lacks site scope",
                    payload={
                        "command": REVOKE_INVITE_COMMAND,
                        "invite_token": invite_token,
                        "reason": "site_scope",
                    },
                )
                return {
                    "command": "revoke_invite",
                    "status": "denied",
                    "reason": "site_scope",
                }

        if invite.claimed_by:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Invite already claimed and cannot be revoked.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=_primary_site(invite.site_ids),
                actor_id=binding.hospo_user_id,
                action="revoke_invite",
                status="denied",
                message="Invite already claimed",
                payload={
                    "command": REVOKE_INVITE_COMMAND,
                    "invite_token": invite_token,
                    "reason": "already_claimed",
                },
            )
            return {
                "command": "revoke_invite",
                "status": "denied",
                "reason": "already_claimed",
            }

        if invite.revoked:
            self._telegram.send_message(chat_id=chat_id, text="Invite already revoked.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=_primary_site(invite.site_ids),
                actor_id=binding.hospo_user_id,
                action="revoke_invite",
                status="noop",
                message="Invite already revoked",
                payload={
                    "command": REVOKE_INVITE_COMMAND,
                    "invite_token": invite_token,
                    "reason": "already_revoked",
                },
            )
            return {"command": "revoke_invite", "status": "noop", "invite_token": invite_token}

        updated = self._identity_store.revoke_invite(
            invite_token,
            revoked_by_user_id=binding.hospo_user_id,
        )
        self._telegram.send_message(chat_id=chat_id, text="Invite revoked.")
        self._emit_invite_revoked_event(
            tenant_id=tenant_id,
            site_id=_primary_site(updated.site_ids),
            actor_id=binding.hospo_user_id,
            invite=updated,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=_primary_site(updated.site_ids),
            actor_id=binding.hospo_user_id,
            action="revoke_invite",
            status="success",
            message="Invite revoked",
            payload={
                "command": REVOKE_INVITE_COMMAND,
                "invite_token": invite_token,
                "roles": list(updated.roles),
                "site_ids": list(updated.site_ids),
                "revoked_at": updated.revoked_at.isoformat() if updated.revoked_at else None,
            },
        )
        return {"command": "revoke_invite", "status": "revoked", "invite_token": invite_token}

    def _handle_deactivate_user(
        self,
        *,
        tenant_id: str,
        binding: UserBinding,
        user: UserContext,
        chat_id: str,
        args: list[str],
        raw_text: str,
    ) -> dict[str, Any]:
        try:
            assert_role_allowed("deactivate_user", user)
        except RBACError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="deactivate_user",
                status="denied",
                message=str(exc),
                payload={
                    "command": DEACTIVATE_USER_COMMAND,
                    "text": raw_text,
                    "reason": "rbac",
                },
            )
            return {"command": "deactivate_user", "status": "denied", "reason": "rbac"}

        if not args:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Usage: /deactivate_user <telegram_user_id>",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="deactivate_user",
                status="denied",
                message="Missing target",
                payload={
                    "command": DEACTIVATE_USER_COMMAND,
                    "text": raw_text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "deactivate_user", "status": "denied", "reason": "invalid_command"}

        target_id = " ".join(args).strip().lstrip("@")
        if not target_id:
            self._telegram.send_message(
                chat_id=chat_id,
                text="Usage: /deactivate_user <telegram_user_id>",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="deactivate_user",
                status="denied",
                message="Missing target",
                payload={
                    "command": DEACTIVATE_USER_COMMAND,
                    "text": raw_text,
                    "reason": "invalid_command",
                },
            )
            return {"command": "deactivate_user", "status": "denied", "reason": "invalid_command"}

        target_binding = self._identity_store.lookup_binding(tenant_id, target_id)
        if not target_binding:
            self._telegram.send_message(
                chat_id=chat_id,
                text="That user is not onboarded.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=binding.hospo_user_id,
                action="deactivate_user",
                status="denied",
                message="Target not onboarded",
                payload={
                    "command": DEACTIVATE_USER_COMMAND,
                    "target_id": target_id,
                    "reason": "unbound_user",
                },
            )
            return {"command": "deactivate_user", "status": "denied", "reason": "unbound_user"}

        if binding.site_ids and target_binding.site_ids:
            if not set(binding.site_ids).intersection(target_binding.site_ids):
                self._telegram.send_message(
                    chat_id=chat_id,
                    text="You do not have access to that user's site.",
                )
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=_primary_site(target_binding.site_ids),
                    actor_id=binding.hospo_user_id,
                    action="deactivate_user",
                    status="denied",
                    message="User lacks site scope",
                    payload={
                        "command": DEACTIVATE_USER_COMMAND,
                        "target_id": target_id,
                        "reason": "site_scope",
                    },
                )
                return {"command": "deactivate_user", "status": "denied", "reason": "site_scope"}

        if not target_binding.active:
            self._telegram.send_message(
                chat_id=chat_id,
                text=f"User {target_id} is already deactivated.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=_primary_site(target_binding.site_ids),
                actor_id=binding.hospo_user_id,
                action="deactivate_user",
                status="noop",
                message="User already inactive",
                payload={
                    "command": DEACTIVATE_USER_COMMAND,
                    "target_id": target_id,
                    "reason": "already_inactive",
                },
            )
            return {"command": "deactivate_user", "status": "noop", "target_id": target_id}

        updated = self._identity_store.deactivate_user(tenant_id, target_id)
        self._telegram.send_message(
            chat_id=chat_id,
            text=f"User {target_id} deactivated.",
        )
        self._emit_user_deactivated_event(
            tenant_id=tenant_id,
            site_id=_primary_site(updated.site_ids),
            actor_id=binding.hospo_user_id,
            target_id=target_id,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=_primary_site(updated.site_ids),
            actor_id=binding.hospo_user_id,
            action="deactivate_user",
            status="success",
            message="User deactivated",
            payload={
                "command": DEACTIVATE_USER_COMMAND,
                "target_id": target_id,
                "roles": list(updated.roles),
                "site_ids": list(updated.site_ids),
            },
        )
        return {
            "command": "deactivate_user",
            "status": "success",
            "target_id": target_id,
            "site_ids": list(updated.site_ids),
        }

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

    def _emit_group_bound_event(
        self,
        *,
        tenant_id: str,
        site_id: str,
        group_type: str,
        chat_id: str,
        actor_id: str | None,
        permissions: Mapping[str, bool],
        errors: Mapping[str, str],
    ) -> None:
        if not self._event_store:
            return
        now = datetime.now(timezone.utc)
        idempotency_key = (
            f"{build_group_binding_idempotency_key(tenant_id, site_id, group_type)}"
            ":WF-ONB-TELEGRAM-GROUP-BIND"
        )
        entry = EventLogEntry(
            event_id=str(uuid4()),
            event_type="telegram.group.bound",
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=chat_id,
            correlation_id=None,
            idempotency_key=idempotency_key,
            payload={
                "group_type": group_type,
                "chat_id": chat_id,
                "actor_id": actor_id,
                "permissions": dict(permissions),
                "permission_errors": dict(errors),
            },
        )
        self._event_store.record(entry)

    def _emit_invite_created_event(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        invite: InviteToken,
        invite_link: str,
    ) -> None:
        if not self._event_store:
            return
        now = datetime.now(timezone.utc)
        entry = EventLogEntry(
            event_id=str(uuid4()),
            event_type="onboarding.invite.created",
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=invite.token,
            correlation_id=None,
            idempotency_key=f"{tenant_id}:{invite.token}:invite_created",
            payload={
                "invite_token": invite.token,
                "invite_link": invite_link,
                "roles": list(invite.roles),
                "site_ids": list(invite.site_ids),
                "created_by": actor_id,
                "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
                "single_use": invite.single_use,
            },
        )
        self._event_store.record(entry)

    def _emit_invite_revoked_event(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        invite: InviteToken,
    ) -> None:
        if not self._event_store:
            return
        now = datetime.now(timezone.utc)
        entry = EventLogEntry(
            event_id=str(uuid4()),
            event_type="onboarding.invite.revoked",
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=invite.token,
            correlation_id=None,
            idempotency_key=f"{tenant_id}:{invite.token}:invite_revoked",
            payload={
                "invite_token": invite.token,
                "revoked_by": actor_id,
                "revoked_at": invite.revoked_at.isoformat() if invite.revoked_at else None,
                "roles": list(invite.roles),
                "site_ids": list(invite.site_ids),
            },
        )
        self._event_store.record(entry)

    def _emit_user_deactivated_event(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        target_id: str,
    ) -> None:
        if not self._event_store:
            return
        now = datetime.now(timezone.utc)
        entry = EventLogEntry(
            event_id=str(uuid4()),
            event_type="security.telegram_user.deactivated",
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=target_id,
            correlation_id=None,
            idempotency_key=f"{tenant_id}:{target_id}:telegram_user_deactivated",
            payload={
                "target_id": target_id,
                "deactivated_by": actor_id,
            },
        )
        self._event_store.record(entry)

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
    targets: list[tuple[str, str, str]] = []
    for group_type, (field, label) in SITE_GROUP_FIELDS.items():
        value = telegram.get(field)
        if value is None:
            continue
        chat_id = str(value).strip()
        if not chat_id:
            continue
        targets.append((group_type, chat_id, label))
    return targets
