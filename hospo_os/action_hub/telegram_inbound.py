from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from hospo_os.action_hub.source_messages import (
    InMemorySourceMessageStore,
    SourceMessage,
    SourceMessageStore,
)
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


class TelegramWebhookAuthError(RuntimeError):
    pass


class TelegramWebhookPayloadError(RuntimeError):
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
    ) -> None:
        self._settings = settings
        self._gcs = gcs
        self._idempotency = idempotency
        self._source_messages = source_messages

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
        messages = normalise_update(
            tenant_id=tenant_id,
            site_id=site_id,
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

        return {
            "ok": True,
            "update_id": update_id,
            "raw_gcs_uri": raw_obj.gs_uri,
            "messages_written": written,
        }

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


def build_default_telegram_handler() -> TelegramWebhookHandler:
    settings = TelegramWebhookSettings.from_env()
    return TelegramWebhookHandler(
        settings=settings,
        gcs=InMemoryGcsClient(),
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
    )
