from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from hospo_os.action_hub.messaging_bindings import (
    ChatBindingStore,
    InMemoryChatBindingStore,
)
from hospo_os.action_hub.source_messages import (
    InMemorySourceMessageStore,
    SourceMessage,
    SourceMessageStore,
)
from hospo_os.audit_log import AuditLogEntry, AuditLogStore, InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError
from hospo_os.auth.rbac import RBACError, UserContext, assert_role_allowed
from hospo_os.idempotency.store import (
    IdempotencyStore,
    build_provider_message_key,
    build_telegram_update_key,
)
from hospo_os.storage.gcs import GcsClient, GcsObject, InMemoryGcsClient

TELEGRAM_SECRET_HEADER = "x-telegram-bot-api-secret-token"
DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_SECRET_ENV = "HOSPO_TELEGRAM_WEBHOOK_SECRET"

MESSAGE_KEYS = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
)
GROUP_CHAT_TYPES = ("group", "supergroup")


class TelegramWebhookAuthError(RuntimeError):
    pass


class TelegramWebhookPayloadError(RuntimeError):
    pass


class BindCommandError(RuntimeError):
    pass


@dataclass(frozen=True)
class TelegramWebhookSettings:
    secret_token: str
    raw_bucket: str

    @classmethod
    def from_env(cls) -> "TelegramWebhookSettings":
        secret = os.environ.get(DEFAULT_SECRET_ENV, "dev-secret")
        bucket = os.environ.get(DEFAULT_RAW_BUCKET_ENV, "hospo-raw")
        return cls(secret_token=secret, raw_bucket=bucket)


def build_raw_update_object_path(tenant_id: str, update_id: str) -> str:
    cleaned = tenant_id.strip()
    if not cleaned:
        raise ValueError("tenant_id must be non-empty")
    return f"tenants/{cleaned}/raw/telegram/updates/{update_id}.json"


def _extract_message(update: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    for key in MESSAGE_KEYS:
        if key in update:
            payload = update[key]
            if isinstance(payload, Mapping):
                return key, payload
    return None


def _extract_text(message: Mapping[str, Any]) -> str | None:
    text = message.get("text")
    if isinstance(text, str):
        return text
    caption = message.get("caption")
    if isinstance(caption, str):
        return caption
    poll = message.get("poll")
    if isinstance(poll, Mapping):
        question = poll.get("question")
        if isinstance(question, str):
            return question
    return None


def _extract_media_count(message: Mapping[str, Any]) -> int | None:
    count = 0
    photos = message.get("photo")
    if isinstance(photos, list):
        count += len(photos)
    for key in (
        "document",
        "audio",
        "voice",
        "video",
        "video_note",
        "animation",
        "sticker",
    ):
        if key in message:
            count += 1
    return count or None


def _extract_id(container: Mapping[str, Any], key: str = "id") -> str | None:
    value = container.get(key)
    if value is None:
        return None
    return str(value)


def _is_group_chat(chat_type: str | None) -> bool:
    return chat_type in GROUP_CHAT_TYPES


def _parse_bind_command(text: str | None) -> tuple[str, str] | None:
    if not text:
        return None
    parts = text.strip().split()
    if not parts:
        return None
    command = parts[0].split("@", 1)[0].lower()
    if command != "/bind":
        return None
    if len(parts) < 3:
        raise BindCommandError("Usage: /bind <site_id> <chat_purpose>")
    site_id = parts[1].strip()
    chat_purpose = " ".join(parts[2:]).strip()
    if not site_id or not chat_purpose:
        raise BindCommandError("Usage: /bind <site_id> <chat_purpose>")
    return site_id, chat_purpose


def normalise_update(
    *,
    tenant_id: str,
    site_id: str | None,
    update: Mapping[str, Any],
    raw_gcs_uri: str,
) -> list[SourceMessage]:
    extracted = _extract_message(update)
    if not extracted:
        return []
    message_kind, message = extracted

    message_id = message.get("message_id")
    if message_id is None:
        return []

    chat = message.get("chat")
    from_user = message.get("from") or message.get("sender_chat")
    reply_to = message.get("reply_to_message")

    chat_id = _extract_id(chat) if isinstance(chat, Mapping) else None
    from_id = _extract_id(from_user) if isinstance(from_user, Mapping) else None
    reply_id = _extract_id(reply_to, "message_id") if isinstance(reply_to, Mapping) else None
    thread_id = _extract_id(message, "message_thread_id")

    date_value = message.get("date")
    if isinstance(date_value, (int, float)):
        received_at = datetime.fromtimestamp(date_value, tz=timezone.utc)
    else:
        received_at = datetime.now(timezone.utc)

    return [
        SourceMessage(
            tenant_id=tenant_id,
            site_id=site_id,
            provider="telegram",
            provider_message_id=str(message_id),
            message_kind=message_kind,
            chat_id=chat_id,
            from_id=from_id,
            thread_id=thread_id,
            reply_to_provider_message_id=reply_id,
            received_at=received_at,
            message_text=_extract_text(message),
            media_count=_extract_media_count(message),
            raw_gcs_uri=raw_gcs_uri,
        )
    ]


class TelegramWebhookHandler:
    def __init__(
        self,
        *,
        settings: TelegramWebhookSettings,
        gcs: GcsClient,
        idempotency: IdempotencyStore,
        source_messages: SourceMessageStore,
        identity_store: IdentityStore,
        chat_bindings: ChatBindingStore,
        audit_log: AuditLogStore,
    ) -> None:
        self._settings = settings
        self._gcs = gcs
        self._idempotency = idempotency
        self._source_messages = source_messages
        self._identity_store = identity_store
        self._chat_bindings = chat_bindings
        self._audit_log = audit_log

    def handle_update(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        update: Mapping[str, Any],
        secret_token: str | None,
    ) -> dict[str, Any]:
        self._validate_secret(secret_token)

        update_id = str(update.get("update_id", "")).strip()
        if not update_id:
            raise TelegramWebhookPayloadError("Missing update_id")

        update_key = build_telegram_update_key(tenant_id, update_id)
        if not self._idempotency.check_and_record(update_key):
            return {"ok": True, "update_id": update_id, "deduped": True}

        raw_obj = self._store_raw_update(tenant_id, update_id, update)

        command_result: dict[str, Any] | None = None
        resolved_site_id = site_id
        extracted = _extract_message(update)
        if extracted:
            _message_kind, message = extracted
            chat = message.get("chat") if isinstance(message, Mapping) else None
            chat_id = _extract_id(chat) if isinstance(chat, Mapping) else None
            chat_type = chat.get("type") if isinstance(chat, Mapping) else None
            from_user = message.get("from") or message.get("sender_chat")
            from_id = _extract_id(from_user) if isinstance(from_user, Mapping) else None
            text = _extract_text(message)

            if text:
                command_result = self._handle_bind_command(
                    tenant_id=tenant_id,
                    chat_id=chat_id,
                    chat_type=chat_type,
                    from_id=from_id,
                    message_id=_extract_id(message, "message_id"),
                    text=text,
                )
                if command_result and command_result.get("status") == "bound":
                    resolved_site_id = command_result.get("site_id")

            resolved_site_id = self._resolve_site_id(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                chat_id=chat_id,
                chat_type=chat_type,
            )

        messages = normalise_update(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            update=update,
            raw_gcs_uri=raw_obj.gs_uri,
        )

        written = 0
        for message in messages:
            message_key = build_provider_message_key(
                tenant_id,
                message.provider,
                message.provider_message_id,
            )
            if not self._idempotency.check_and_record(message_key):
                continue
            if self._source_messages.record(message):
                written += 1

        response = {
            "ok": True,
            "update_id": update_id,
            "raw_gcs_uri": raw_obj.gs_uri,
            "messages_written": written,
        }
        if command_result:
            response["command"] = command_result
        return response

    def _validate_secret(self, secret_token: str | None) -> None:
        if not secret_token or secret_token != self._settings.secret_token:
            raise TelegramWebhookAuthError("Invalid webhook secret token")

    def _store_raw_update(
        self, tenant_id: str, update_id: str, update: Mapping[str, Any]
    ) -> GcsObject:
        object_path = build_raw_update_object_path(tenant_id, update_id)
        payload = json.dumps(update, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self._gcs.upload_bytes(
            bucket=self._settings.raw_bucket,
            object_path=object_path,
            data=payload,
            content_type="application/json",
        )

    def _resolve_site_id(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        chat_id: str | None,
        chat_type: str | None,
    ) -> str | None:
        if chat_id and _is_group_chat(chat_type):
            binding = self._chat_bindings.lookup(tenant_id, "telegram", chat_id)
            return binding.site_id if binding else None
        return site_id

    def _handle_bind_command(
        self,
        *,
        tenant_id: str,
        chat_id: str | None,
        chat_type: str | None,
        from_id: str | None,
        message_id: str | None,
        text: str,
    ) -> dict[str, Any] | None:
        try:
            parsed = _parse_bind_command(text)
        except BindCommandError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=from_id,
                action="bind_chat",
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
            return {"command": "bind", "status": "denied", "reason": "invalid_command"}
        if parsed is None:
            return None

        site_id, chat_purpose = parsed
        if not chat_id or not _is_group_chat(chat_type):
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=from_id,
                action="bind_chat",
                status="denied",
                message="Bind requires a group chat",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "chat_purpose": chat_purpose,
                    "reason": "not_group_chat",
                },
            )
            return {"command": "bind", "status": "denied", "reason": "not_group_chat"}

        if not from_id:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=None,
                action="bind_chat",
                status="denied",
                message="Missing Telegram user id",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "chat_purpose": chat_purpose,
                    "reason": "missing_actor",
                },
            )
            return {"command": "bind", "status": "denied", "reason": "missing_actor"}

        try:
            binding = self._identity_store.require_binding(tenant_id, from_id)
        except UnboundUserError:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=from_id,
                action="bind_chat",
                status="denied",
                message="User is not onboarded",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "chat_purpose": chat_purpose,
                    "reason": "unbound_user",
                },
            )
            return {"command": "bind", "status": "denied", "reason": "unbound_user"}

        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )
        try:
            assert_role_allowed("bind_chat", user)
        except RBACError as exc:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="bind_chat",
                status="denied",
                message=str(exc),
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "chat_purpose": chat_purpose,
                    "reason": "rbac",
                },
            )
            return {"command": "bind", "status": "denied", "reason": "rbac"}

        if binding.site_ids and site_id not in binding.site_ids:
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=binding.hospo_user_id,
                action="bind_chat",
                status="denied",
                message="User lacks site scope",
                payload={
                    "provider": "telegram",
                    "chat_id": chat_id,
                    "chat_type": chat_type,
                    "message_id": message_id,
                    "chat_purpose": chat_purpose,
                    "reason": "site_scope",
                },
            )
            return {"command": "bind", "status": "denied", "reason": "site_scope"}

        chat_binding = self._chat_bindings.bind(
            tenant_id=tenant_id,
            provider="telegram",
            chat_id=chat_id,
            site_id=site_id,
            chat_purpose=chat_purpose,
            created_by=binding.hospo_user_id,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=binding.hospo_user_id,
            action="bind_chat",
            status="success",
            message="Chat bound",
            payload={
                "provider": "telegram",
                "chat_id": chat_id,
                "chat_type": chat_type,
                "message_id": message_id,
                "chat_purpose": chat_purpose,
            },
        )
        return {
            "command": "bind",
            "status": "bound",
            "tenant_id": tenant_id,
            "site_id": chat_binding.site_id,
            "chat_id": chat_binding.chat_id,
            "chat_purpose": chat_binding.chat_purpose,
        }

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


def build_default_telegram_handler() -> TelegramWebhookHandler:
    settings = TelegramWebhookSettings.from_env()
    return TelegramWebhookHandler(
        settings=settings,
        gcs=InMemoryGcsClient(),
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
        identity_store=IdentityStore(),
        chat_bindings=InMemoryChatBindingStore(),
        audit_log=InMemoryAuditLogStore(),
    )
