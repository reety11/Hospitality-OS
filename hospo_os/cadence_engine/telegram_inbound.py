from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping

from hospo_os.action_hub.config import get_effective_config
from hospo_os.action_hub.messaging_bindings import ChatBindingStore, InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import (
    InMemorySourceMessageStore,
    SourceMessage,
    SourceMessageStore,
)
from hospo_os.audit_log import AuditLogEntry, AuditLogStore, InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError
from hospo_os.auth.rbac import RBACError, UserContext, assert_role_allowed
from hospo_os.cadence_engine.booking_pace import InMemoryBookingSnapshotStore
from hospo_os.cadence_engine.forecasting import (
    ForecastService,
    InMemoryForecastActualsStore,
    InMemoryForecastApprovalSessionStore,
    InMemoryForecastVersionStore,
)
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    VoiceAttachmentInfo,
    build_shift_report_claim_callback,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    _resolve_timezone as _resolve_shift_report_timezone,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    _service_windows_from_config,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    InMemoryWeeklyReviewSessionStore,
    InMemoryWeeklyReviewVersionStore,
    WeeklyReviewFlowService,
)
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.idempotency.store import (
    IdempotencyStore,
    build_provider_message_key,
    build_telegram_callback_key,
    build_telegram_update_key,
)
from hospo_os.onboarding.config import get_effective_onboarding_config
from hospo_os.onboarding.telegram_onboarding import (
    InMemoryGroupInviteStore,
    TelegramOnboardingService,
)
from hospo_os.onboarding.xero_mapping import (
    InMemoryClarificationStore,
    InMemoryMappingDecisionStore,
    XeroMappingService,
)
from hospo_os.storage.gcs import GcsClient, GcsObject, InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient, TelegramClient
from hospo_os.telegram.files import (
    TelegramApiFileClient,
    TelegramFileClient,
    TelegramFileClientError,
)

TELEGRAM_SECRET_HEADER = "x-telegram-bot-api-secret-token"
DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_SECRET_ENV = "HOSPO_TELEGRAM_WEBHOOK_SECRET"
DEFAULT_TELEGRAM_BOT_TOKEN_ENV = "HOSPO_TELEGRAM_BOT_TOKEN"

MESSAGE_KEYS = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
)
GROUP_CHAT_TYPES = ("group", "supergroup")


class CadenceTelegramWebhookAuthError(RuntimeError):
    pass


class CadenceTelegramWebhookPayloadError(RuntimeError):
    pass


class BindCommandError(RuntimeError):
    pass


@dataclass(frozen=True)
class CadenceTelegramWebhookSettings:
    secret_token: str
    raw_bucket: str

    @classmethod
    def from_env(cls) -> "CadenceTelegramWebhookSettings":
        secret = os.environ.get(DEFAULT_SECRET_ENV, "dev-secret")
        bucket = os.environ.get(DEFAULT_RAW_BUCKET_ENV, "hospo-raw")
        return cls(secret_token=secret, raw_bucket=bucket)


@dataclass(frozen=True)
class TelegramMediaAttachment:
    file_id: str
    content_type: str
    file_name: str | None
    file_size: int | None
    duration_seconds: int | None
    kind: str


@dataclass(frozen=True)
class StoredTelegramAttachment:
    file_id: str
    kind: str
    content_type: str
    file_name: str | None
    file_size: int | None
    duration_seconds: int | None
    gs_uri: str | None
    error: str | None


def build_raw_update_object_path(tenant_id: str, update_id: str) -> str:
    cleaned = tenant_id.strip()
    if not cleaned:
        raise ValueError("tenant_id must be non-empty")
    return f"tenants/{cleaned}/raw/telegram/cadence/updates/{update_id}.json"


def build_raw_media_object_path(tenant_id: str, update_id: str, file_id: str) -> str:
    cleaned = tenant_id.strip()
    if not cleaned:
        raise ValueError("tenant_id must be non-empty")
    return f"tenants/{cleaned}/raw/telegram/cadence/media/{update_id}/{file_id}"


def build_raw_media_metadata_object_path(tenant_id: str, update_id: str, file_id: str) -> str:
    cleaned = tenant_id.strip()
    if not cleaned:
        raise ValueError("tenant_id must be non-empty")
    return f"tenants/{cleaned}/raw/telegram/cadence/media/{update_id}/{file_id}.metadata.json"


def _extract_message(update: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    for key in MESSAGE_KEYS:
        if key in update:
            payload = update[key]
            if isinstance(payload, Mapping):
                return key, payload
    return None


def _extract_id(container: Mapping[str, Any], key: str = "id") -> str | None:
    value = container.get(key)
    if value is None:
        return None
    return str(value)


def _extract_text(message: Mapping[str, Any]) -> str | None:
    text = message.get("text")
    if isinstance(text, str):
        return text
    caption = message.get("caption")
    if isinstance(caption, str):
        return caption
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


def _select_largest_photo(photos: list[Any]) -> Mapping[str, Any]:
    best: Mapping[str, Any] | None = None
    best_score = -1
    for photo in photos:
        if not isinstance(photo, Mapping):
            continue
        size = photo.get("file_size")
        if isinstance(size, int):
            score = size
        else:
            width = photo.get("width")
            height = photo.get("height")
            if isinstance(width, int) and isinstance(height, int):
                score = width * height
            else:
                score = 0
        if score >= best_score:
            best = photo
            best_score = score
    if best is None and photos:
        fallback = photos[-1]
        if isinstance(fallback, Mapping):
            return fallback
    return best or {}


def _extract_attachments(message: Mapping[str, Any]) -> list[TelegramMediaAttachment]:
    attachments: list[TelegramMediaAttachment] = []

    photos = message.get("photo")
    if isinstance(photos, list) and photos:
        best_photo = _select_largest_photo(photos)
        file_id = _extract_id(best_photo, "file_id")
        if file_id:
            file_size = best_photo.get("file_size")
            attachments.append(
                TelegramMediaAttachment(
                    file_id=file_id,
                    content_type="image/jpeg",
                    file_name=None,
                    file_size=file_size if isinstance(file_size, int) else None,
                    duration_seconds=None,
                    kind="photo",
                )
            )

    def append_attachment(container: Mapping[str, Any], *, kind: str, default_mime: str) -> None:
        file_id = _extract_id(container, "file_id")
        if not file_id:
            return
        mime = container.get("mime_type")
        content_type = mime if isinstance(mime, str) and mime else default_mime
        file_name = container.get("file_name")
        file_size = container.get("file_size")
        duration = container.get("duration")
        attachments.append(
            TelegramMediaAttachment(
                file_id=file_id,
                content_type=content_type,
                file_name=str(file_name) if isinstance(file_name, str) else None,
                file_size=file_size if isinstance(file_size, int) else None,
                duration_seconds=duration if isinstance(duration, int) else None,
                kind=kind,
            )
        )

    document = message.get("document")
    if isinstance(document, Mapping):
        append_attachment(document, kind="document", default_mime="application/octet-stream")

    audio = message.get("audio")
    if isinstance(audio, Mapping):
        append_attachment(audio, kind="audio", default_mime="audio/mpeg")

    voice = message.get("voice")
    if isinstance(voice, Mapping):
        append_attachment(voice, kind="voice", default_mime="audio/ogg")

    video = message.get("video")
    if isinstance(video, Mapping):
        append_attachment(video, kind="video", default_mime="video/mp4")

    video_note = message.get("video_note")
    if isinstance(video_note, Mapping):
        append_attachment(video_note, kind="video_note", default_mime="video/mp4")

    animation = message.get("animation")
    if isinstance(animation, Mapping):
        append_attachment(animation, kind="animation", default_mime="image/gif")

    sticker = message.get("sticker")
    if isinstance(sticker, Mapping):
        append_attachment(sticker, kind="sticker", default_mime="image/webp")

    return attachments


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


def _parse_weekly_review_command(text: str | None) -> bool:
    if not text:
        return False
    trimmed = text.strip()
    if not trimmed.startswith("/"):
        return False
    command = trimmed.split()[0].split("@", 1)[0].lower()
    return command == "/weeklyreview"


def _parse_shift_report_command(text: str | None) -> dict[str, str | None] | None:
    if not text:
        return None
    trimmed = text.strip()
    if not trimmed.startswith("/"):
        return None
    parts = trimmed.split()
    command = parts[0].split("@", 1)[0].lower()
    if command != "/shiftreport":
        return None
    section_type = None
    if len(parts) > 1:
        candidate = parts[1].strip().lower()
        if candidate in {"single", "foh", "boh"}:
            section_type = candidate
    return {"section_type": section_type}


def _resolve_shift_report_service(
    *,
    tenant_id: str,
    site_id: str,
    now_utc: datetime,
) -> tuple[date, str]:
    try:
        effective = get_effective_config(tenant_id, site_id)
    except Exception:
        return now_utc.date(), "shift"
    tz = _resolve_shift_report_timezone(effective)
    windows = _service_windows_from_config(effective)
    now_local = now_utc.astimezone(tz)
    if not windows:
        return now_local.date(), "shift"

    active: list[tuple[datetime, date, str]] = []
    past: list[tuple[datetime, date, str]] = []
    for service_date in (now_local.date(), (now_local - timedelta(days=1)).date()):
        for window in windows:
            if not window.enabled:
                continue
            if window.days and service_date.weekday() not in window.days:
                continue
            start_local = datetime.combine(service_date, window.start, tzinfo=tz)
            end_local = datetime.combine(service_date, window.end, tzinfo=tz)
            if window.end <= window.start:
                end_local += timedelta(days=1)
            if start_local <= now_local <= end_local:
                active.append((start_local, service_date, window.service_name))
            elif end_local <= now_local:
                past.append((end_local, service_date, window.service_name))

    if active:
        active.sort(key=lambda item: item[0], reverse=True)
        _, service_date, service_name = active[0]
        return service_date, service_name
    if past:
        past.sort(key=lambda item: item[0], reverse=True)
        _, service_date, service_name = past[0]
        return service_date, service_name

    window = windows[0]
    return now_local.date(), window.service_name


def normalise_update(
    *,
    tenant_id: str,
    site_id: str | None,
    update: Mapping[str, Any],
    raw_gcs_uri: str,
    attachment_gcs_uris: list[str] | None = None,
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
            attachment_gcs_uris=list(attachment_gcs_uris or []),
        )
    ]


class CadenceTelegramWebhookHandler:
    def __init__(
        self,
        *,
        settings: CadenceTelegramWebhookSettings,
        gcs: GcsClient,
        idempotency: IdempotencyStore,
        source_messages: SourceMessageStore,
        identity_store: IdentityStore,
        chat_bindings: ChatBindingStore,
        audit_log: AuditLogStore,
        telegram_file_client: TelegramFileClient | None = None,
        telegram_client: TelegramClient | None = None,
        shift_report_flow: ShiftReportFlowService | None = None,
        forecast_service: ForecastService | None = None,
        weekly_review_flow: WeeklyReviewFlowService | None = None,
        onboarding_service: TelegramOnboardingService | None = None,
    ) -> None:
        self._settings = settings
        self._gcs = gcs
        self._idempotency = idempotency
        self._source_messages = source_messages
        self._identity_store = identity_store
        self._chat_bindings = chat_bindings
        self._audit_log = audit_log
        self._telegram_files = telegram_file_client
        self._telegram_client = telegram_client
        self._shift_report_flow = shift_report_flow
        self._forecast_service = forecast_service
        self._weekly_review_flow = weekly_review_flow
        self._onboarding_service = onboarding_service

    @property
    def forecast_service(self) -> ForecastService | None:
        return self._forecast_service

    @property
    def shift_report_flow(self) -> ShiftReportFlowService | None:
        return self._shift_report_flow

    @property
    def weekly_review_flow(self) -> WeeklyReviewFlowService | None:
        return self._weekly_review_flow

    @property
    def identity_store(self) -> IdentityStore:
        return self._identity_store

    @property
    def telegram_client(self) -> TelegramClient | None:
        return self._telegram_client

    @property
    def audit_log(self) -> AuditLogStore:
        return self._audit_log

    def _is_user_whitelisted(self, tenant_id: str, telegram_user_id: str | None) -> bool:
        if not telegram_user_id:
            return False
        binding = self._identity_store.lookup_binding(tenant_id, telegram_user_id)
        return bool(binding and binding.active)

    def _resolve_whitelist_enforced(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        telegram_user_id: str | None,
    ) -> bool:
        resolved_site_id = site_id
        if not resolved_site_id and telegram_user_id:
            binding = self._identity_store.lookup_binding(tenant_id, telegram_user_id)
            if binding and binding.site_ids:
                resolved_site_id = binding.site_ids[0]
        if not resolved_site_id:
            return True
        try:
            config = get_effective_onboarding_config(tenant_id, resolved_site_id)
        except Exception:  # noqa: BLE001
            return True
        telegram = config.get("telegram") if isinstance(config, Mapping) else None
        if isinstance(telegram, Mapping):
            return bool(telegram.get("whitelist_enforced", True))
        return True

    def _should_block_unwhitelisted(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        telegram_user_id: str | None,
    ) -> bool:
        if not telegram_user_id:
            return False
        if not self._resolve_whitelist_enforced(
            tenant_id=tenant_id,
            site_id=site_id,
            telegram_user_id=telegram_user_id,
        ):
            return False
        return not self._is_user_whitelisted(tenant_id, telegram_user_id)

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
            raise CadenceTelegramWebhookPayloadError("Missing update_id")

        update_key = build_telegram_update_key(tenant_id, update_id)
        if not self._idempotency.check_and_record(update_key):
            return {"ok": True, "update_id": update_id, "deduped": True}

        raw_obj = self._store_raw_update(tenant_id, update_id, update)

        callback_query = update.get("callback_query")
        if isinstance(callback_query, Mapping):
            return self._handle_callback_update(
                tenant_id=tenant_id,
                site_id=site_id,
                update_id=update_id,
                raw_gcs_uri=raw_obj.gs_uri,
                callback_query=callback_query,
            )

        command_result: dict[str, Any] | None = None
        weekly_review_command_result: dict[str, Any] | None = None
        shift_report_command_result: dict[str, Any] | None = None
        dm_result: dict[str, Any] | None = None
        weekly_review_dm: dict[str, Any] | None = None
        forecast_result: dict[str, Any] | None = None
        onboarding_result: dict[str, Any] | None = None
        block_actions = False
        allow_unbound_shift_report = False
        resolved_site_id = site_id
        chat_type: str | None = None
        chat_id: str | None = None
        from_id: str | None = None
        text: str | None = None
        attachment_gcs_uris: list[str] = []
        voice_gcs_uris: list[str] = []
        extracted = _extract_message(update)
        if extracted:
            _message_kind, message = extracted
            chat = message.get("chat") if isinstance(message, Mapping) else None
            chat_id = _extract_id(chat) if isinstance(chat, Mapping) else None
            chat_type = chat.get("type") if isinstance(chat, Mapping) else None
            from_user = message.get("from") or message.get("sender_chat")
            from_id = _extract_id(from_user) if isinstance(from_user, Mapping) else None
            text = _extract_text(message)
            whitelist_blocked = self._should_block_unwhitelisted(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                telegram_user_id=from_id,
            )
            allow_unbound_shift_report = (
                whitelist_blocked
                and chat_type == "private"
                and _parse_shift_report_command(text) is not None
            )

            if text and chat_type == "private" and from_id and self._onboarding_service is not None:
                onboarding_result = self._onboarding_service.handle_start(
                    tenant_id=tenant_id,
                    telegram_user_id=from_id,
                    chat_id=chat_id or from_id,
                    text=text,
                )
                if onboarding_result is not None:
                    block_actions = True
                if not whitelist_blocked:
                    staff_command_result = self._onboarding_service.handle_staff_command(
                        tenant_id=tenant_id,
                        telegram_user_id=from_id,
                        chat_id=chat_id or from_id,
                        text=text,
                    )
                    if staff_command_result is not None:
                        command_result = staff_command_result
                        block_actions = True

            bind_site_group_result = None
            if text and self._onboarding_service is not None and not whitelist_blocked:
                bind_site_group_result = self._onboarding_service.handle_bind_site_group_command(
                    tenant_id=tenant_id,
                    chat_id=chat_id,
                    chat_type=chat_type,
                    from_id=from_id,
                    message_id=_extract_id(message, "message_id"),
                    text=text,
                )
                if bind_site_group_result is not None:
                    command_result = bind_site_group_result
                    resolved_site_id = bind_site_group_result.get("site_id") or resolved_site_id

            if text and bind_site_group_result is None and not whitelist_blocked:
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

            if whitelist_blocked:
                block_actions = True

            resolved_site_id = self._resolve_site_id(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                chat_id=chat_id,
                chat_type=chat_type,
            )
            stored_attachments = self._store_telegram_attachments(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                update_id=update_id,
                message=message,
            )
            attachment_gcs_uris = [
                attachment.gs_uri
                for attachment in stored_attachments
                if isinstance(attachment.gs_uri, str)
            ]
            voice_gcs_uris = [
                attachment.gs_uri
                for attachment in stored_attachments
                if attachment.kind == "voice" and isinstance(attachment.gs_uri, str)
            ]
            voice_attachment_metadata = [
                VoiceAttachmentInfo(
                    gs_uri=attachment.gs_uri,
                    duration_seconds=attachment.duration_seconds,
                    file_size=attachment.file_size,
                )
                for attachment in stored_attachments
                if attachment.kind == "voice" and isinstance(attachment.gs_uri, str)
            ]
            if (
                (text or voice_gcs_uris)
                and chat_type == "private"
                and from_id
                and (not block_actions or allow_unbound_shift_report)
            ):
                shift_report_command = _parse_shift_report_command(text)
                if shift_report_command:
                    shift_report_command_result = self._handle_shift_report_command(
                        tenant_id=tenant_id,
                        site_id=resolved_site_id,
                        chat_id=chat_id,
                        chat_type=chat_type,
                        from_id=from_id,
                        section_type=shift_report_command.get("section_type"),
                    )
                if (
                    text
                    and _parse_weekly_review_command(text)
                    and shift_report_command_result is None
                ):
                    weekly_review_command_result = self._handle_weekly_review_command(
                        tenant_id=tenant_id,
                        site_id=resolved_site_id,
                        chat_id=chat_id,
                        chat_type=chat_type,
                        from_id=from_id,
                    )
                if (
                    text
                    and self._forecast_service is not None
                    and weekly_review_command_result is None
                    and shift_report_command_result is None
                ):
                    approval_result = self._forecast_service.handle_rejection_comment(
                        tenant_id=tenant_id,
                        actor_id=from_id,
                        comment=text,
                    )
                    if approval_result:
                        forecast_result = approval_result.as_dict()
                if (
                    not forecast_result
                    and weekly_review_command_result is None
                    and shift_report_command_result is None
                    and self._weekly_review_flow is not None
                ):
                    weekly_review_dm = self._weekly_review_flow.handle_dm_message(
                        tenant_id=tenant_id,
                        actor_id=from_id,
                        site_id=resolved_site_id,
                        text=text,
                        attachment_gcs_uris=attachment_gcs_uris,
                    )
                if (
                    not forecast_result
                    and weekly_review_command_result is None
                    and weekly_review_dm is None
                    and shift_report_command_result is None
                    and self._shift_report_flow is not None
                ):
                    dm_result = self._shift_report_flow.handle_dm_message(
                        tenant_id=tenant_id,
                        actor_id=from_id,
                        site_id=resolved_site_id,
                        text=text,
                        attachment_gcs_uris=attachment_gcs_uris,
                        voice_attachment_gcs_uris=voice_gcs_uris,
                        voice_attachment_metadata=voice_attachment_metadata,
                    )

        messages = normalise_update(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            update=update,
            raw_gcs_uri=raw_obj.gs_uri,
            attachment_gcs_uris=attachment_gcs_uris,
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
        if onboarding_result:
            response["onboarding"] = onboarding_result
        if weekly_review_command_result:
            response["weekly_review_command"] = weekly_review_command_result
        if shift_report_command_result:
            response["shift_report_command"] = shift_report_command_result
        if dm_result:
            response["shift_report_dm"] = dm_result
        if weekly_review_dm:
            response["weekly_review_dm"] = weekly_review_dm
        if forecast_result:
            response["forecast_approval"] = forecast_result
        return response

    def _handle_callback_update(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        update_id: str,
        raw_gcs_uri: str,
        callback_query: Mapping[str, Any],
    ) -> dict[str, Any]:
        callback_id = str(callback_query.get("id", "")).strip()
        if not callback_id:
            raise CadenceTelegramWebhookPayloadError("Missing callback_query.id")
        callback_key = build_telegram_callback_key(tenant_id, callback_id)
        if not self._idempotency.check_and_record(callback_key):
            return {
                "ok": True,
                "update_id": update_id,
                "raw_gcs_uri": raw_gcs_uri,
                "deduped": True,
                "callback": {"status": "deduped"},
            }

        data = callback_query.get("data")
        actor = callback_query.get("from")
        actor_id = _extract_id(actor) if isinstance(actor, Mapping) else None
        message = callback_query.get("message")
        chat_id = None
        chat_type = None
        message_id = None
        if isinstance(message, Mapping):
            chat = message.get("chat")
            chat_id = _extract_id(chat) if isinstance(chat, Mapping) else None
            chat_type = chat.get("type") if isinstance(chat, Mapping) else None
            message_id = _extract_id(message, "message_id")

        if isinstance(data, str) and self._onboarding_service is not None:
            onboarding_result = self._onboarding_service.handle_callback(
                tenant_id=tenant_id,
                telegram_user_id=actor_id,
                callback_data=data,
                chat_id=chat_id or actor_id,
            )
            if onboarding_result is not None:
                return {
                    "ok": True,
                    "update_id": update_id,
                    "raw_gcs_uri": raw_gcs_uri,
                    "callback": onboarding_result,
                }

        resolved_site_id = site_id
        if chat_id and _is_group_chat(chat_type):
            binding = self._chat_bindings.lookup(tenant_id, "telegram", chat_id)
            if not binding:
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=None,
                    actor_id=actor_id,
                    action="cadence_callback",
                    status="ignored",
                    message="Group chat not bound",
                    payload={
                        "provider": "telegram",
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "callback_id": callback_id,
                        "reason": "unbound_chat",
                    },
                )
                return {
                    "ok": True,
                    "update_id": update_id,
                    "raw_gcs_uri": raw_gcs_uri,
                    "callback": {"status": "ignored", "reason": "unbound_chat"},
                }
            resolved_site_id = binding.site_id

        if self._should_block_unwhitelisted(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            telegram_user_id=actor_id,
        ):
            return {
                "ok": True,
                "update_id": update_id,
                "raw_gcs_uri": raw_gcs_uri,
                "callback": {"status": "ignored", "reason": "unbound_user"},
            }

        recorded = False
        if isinstance(data, str):
            received_at = datetime.now(timezone.utc)
            message_record = SourceMessage(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                provider="telegram",
                provider_message_id=callback_id,
                message_kind="callback_query",
                chat_id=chat_id,
                from_id=actor_id,
                thread_id=None,
                reply_to_provider_message_id=message_id,
                received_at=received_at,
                message_text=data,
                media_count=None,
                raw_gcs_uri=raw_gcs_uri,
                attachment_gcs_uris=[],
            )
            message_key = build_provider_message_key(
                tenant_id,
                message_record.provider,
                message_record.provider_message_id,
            )
            if self._idempotency.check_and_record(message_key):
                recorded = self._source_messages.record(message_record)

        shift_report_result: dict[str, Any] | None = None
        forecast_result: dict[str, Any] | None = None
        if isinstance(data, str) and self._shift_report_flow is not None and actor_id:
            shift_report_result = self._shift_report_flow.handle_claim_callback(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                actor_id=actor_id,
                chat_id=chat_id,
                callback_data=data,
                auto_start=True,
            )
            if shift_report_result and shift_report_result.get("status") == "ignored":
                rerecord_result = self._shift_report_flow.handle_rerecord_callback(
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    callback_data=data,
                )
                if rerecord_result and rerecord_result.get("status") != "ignored":
                    shift_report_result = rerecord_result
            if shift_report_result and shift_report_result.get("status") == "ignored":
                edit_result = self._shift_report_flow.handle_edit_callback(
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    callback_data=data,
                )
                if edit_result and edit_result.get("status") != "ignored":
                    shift_report_result = edit_result
            if shift_report_result and shift_report_result.get("status") == "ignored":
                submit_result = self._shift_report_flow.handle_submit_callback(
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    callback_data=data,
                )
                if submit_result and submit_result.get("status") != "ignored":
                    shift_report_result = submit_result
        if isinstance(data, str) and self._forecast_service is not None and actor_id:
            approval_result = self._forecast_service.handle_approval_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                callback_data=data,
            )
            if approval_result:
                forecast_result = approval_result.as_dict()

        return {
            "ok": True,
            "update_id": update_id,
            "raw_gcs_uri": raw_gcs_uri,
            "callback": {
                "status": "recorded" if recorded else "ignored",
                "chat_id": chat_id,
                "site_id": resolved_site_id,
            },
            "shift_report": shift_report_result,
            "forecast_approval": forecast_result,
        }

    def _validate_secret(self, secret_token: str | None) -> None:
        if not secret_token or secret_token != self._settings.secret_token:
            raise CadenceTelegramWebhookAuthError("Invalid webhook secret token")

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

    def _store_media_metadata(
        self,
        *,
        tenant_id: str,
        update_id: str,
        attachment: TelegramMediaAttachment,
        stored_uri: str | None,
        error: str | None,
    ) -> GcsObject:
        metadata = {
            "provider": "telegram",
            "update_id": update_id,
            "file_id": attachment.file_id,
            "kind": attachment.kind,
            "content_type": attachment.content_type,
            "file_name": attachment.file_name,
            "file_size": attachment.file_size,
            "duration_seconds": attachment.duration_seconds,
            "stored_gcs_uri": stored_uri,
            "error": error,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        payload = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
        object_path = build_raw_media_metadata_object_path(tenant_id, update_id, attachment.file_id)
        return self._gcs.upload_bytes(
            bucket=self._settings.raw_bucket,
            object_path=object_path,
            data=payload,
            content_type="application/json",
        )

    def _store_telegram_attachments(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        update_id: str,
        message: Mapping[str, Any],
    ) -> list[StoredTelegramAttachment]:
        attachments = _extract_attachments(message)
        if not attachments:
            return []
        if not self._telegram_files:
            error = "telegram_file_client_unavailable"
            for attachment in attachments:
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    actor_id=None,
                    action="cadence_media_store",
                    status="failed",
                    message=error,
                    payload={
                        "provider": "telegram",
                        "update_id": update_id,
                        "file_id": attachment.file_id,
                    },
                )
                self._store_media_metadata(
                    tenant_id=tenant_id,
                    update_id=update_id,
                    attachment=attachment,
                    stored_uri=None,
                    error=error,
                )
            return [
                StoredTelegramAttachment(
                    file_id=attachment.file_id,
                    kind=attachment.kind,
                    content_type=attachment.content_type,
                    file_name=attachment.file_name,
                    file_size=attachment.file_size,
                    duration_seconds=attachment.duration_seconds,
                    gs_uri=None,
                    error=error,
                )
                for attachment in attachments
            ]
        stored_attachments: list[StoredTelegramAttachment] = []
        for attachment in attachments:
            error = None
            stored_uri = None
            try:
                data = self._telegram_files.fetch_file(attachment.file_id)
            except TelegramFileClientError as exc:
                error = str(exc)
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    actor_id=None,
                    action="cadence_media_store",
                    status="failed",
                    message=error,
                    payload={
                        "provider": "telegram",
                        "update_id": update_id,
                        "file_id": attachment.file_id,
                    },
                )
            else:
                object_path = build_raw_media_object_path(tenant_id, update_id, attachment.file_id)
                uploaded = self._gcs.upload_bytes(
                    bucket=self._settings.raw_bucket,
                    object_path=object_path,
                    data=data,
                    content_type=attachment.content_type,
                )
                stored_uri = uploaded.gs_uri
            self._store_media_metadata(
                tenant_id=tenant_id,
                update_id=update_id,
                attachment=attachment,
                stored_uri=stored_uri,
                error=error,
            )
            stored_attachments.append(
                StoredTelegramAttachment(
                    file_id=attachment.file_id,
                    kind=attachment.kind,
                    content_type=attachment.content_type,
                    file_name=attachment.file_name,
                    file_size=attachment.file_size,
                    duration_seconds=attachment.duration_seconds,
                    gs_uri=stored_uri,
                    error=error,
                )
            )
        return stored_attachments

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

    def _handle_weekly_review_command(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        chat_id: str | None,
        chat_type: str | None,
        from_id: str | None,
    ) -> dict[str, Any] | None:
        if not from_id:
            return {"command": "weekly_review", "status": "denied", "reason": "missing_actor"}
        if not chat_id or chat_type != "private":
            return {"command": "weekly_review", "status": "denied", "reason": "not_private"}
        if self._weekly_review_flow is None:
            return {"command": "weekly_review", "status": "disabled"}
        result = self._weekly_review_flow.start_manual_review(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=from_id,
        )
        return {"command": "weekly_review", **result}

    def _handle_shift_report_command(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        chat_id: str | None,
        chat_type: str | None,
        from_id: str | None,
        section_type: str | None = None,
    ) -> dict[str, Any] | None:
        if not from_id:
            return {"command": "shift_report", "status": "denied", "reason": "missing_actor"}
        if not chat_id or chat_type != "private":
            return {"command": "shift_report", "status": "denied", "reason": "not_private"}
        if self._shift_report_flow is None:
            return {"command": "shift_report", "status": "disabled"}

        try:
            binding = self._identity_store.require_binding(tenant_id, from_id)
        except UnboundUserError:
            if self._telegram_client:
                self._telegram_client.send_message(
                    chat_id=str(from_id),
                    text="Please complete onboarding before submitting shift reports.",
                )
            return {"command": "shift_report", "status": "denied", "reason": "unbound_user"}

        resolved_site_id = site_id or (binding.site_ids[0] if binding.site_ids else None)
        if not resolved_site_id:
            if self._telegram_client:
                self._telegram_client.send_message(
                    chat_id=str(from_id),
                    text="You're not assigned to this site.",
                )
            return {"command": "shift_report", "status": "denied", "reason": "missing_site"}

        now_utc = datetime.now(timezone.utc)
        service_date, service_name = _resolve_shift_report_service(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            now_utc=now_utc,
        )
        claim_data = build_shift_report_claim_callback(
            site_id=resolved_site_id,
            service_date=service_date,
            service_name=service_name,
            section_type=section_type or "single",
        )
        result = self._shift_report_flow.handle_claim_callback(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=from_id,
            chat_id=chat_id,
            callback_data=claim_data,
            auto_start=True,
            now=now_utc,
        )
        return {"command": "shift_report", **result}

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


def build_default_cadence_telegram_handler() -> CadenceTelegramWebhookHandler:
    settings = CadenceTelegramWebhookSettings.from_env()
    bot_token = os.environ.get(DEFAULT_TELEGRAM_BOT_TOKEN_ENV)
    telegram_files: TelegramFileClient | None = None
    if bot_token:
        telegram_files = TelegramApiFileClient(bot_token)
    identity_store = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    telegram_client = InMemoryTelegramClient()
    event_store = InMemoryEventLogStore()
    group_invite_store = InMemoryGroupInviteStore()
    clarification_store = InMemoryClarificationStore()
    mapping_store = InMemoryMappingDecisionStore()
    xero_mapping_service = XeroMappingService(
        identity_store=identity_store,
        telegram_client=telegram_client,
        clarification_store=clarification_store,
        mapping_store=mapping_store,
        audit_log=audit_log,
        event_store=event_store,
        config_provider=get_effective_onboarding_config,
        llm_client=None,
    )
    onboarding_service = TelegramOnboardingService(
        identity_store=identity_store,
        audit_log=audit_log,
        event_store=event_store,
        telegram_client=telegram_client,
        config_provider=get_effective_onboarding_config,
        group_invite_store=group_invite_store,
        bot_username=None,
        xero_mapping_service=xero_mapping_service,
    )
    forecast_versions = InMemoryForecastVersionStore()
    forecast_actuals = InMemoryForecastActualsStore()
    forecast_service = ForecastService(
        version_store=forecast_versions,
        actuals_store=forecast_actuals,
        booking_snapshot_store=InMemoryBookingSnapshotStore(),
        approval_session_store=InMemoryForecastApprovalSessionStore(),
        identity_store=identity_store,
        telegram_client=telegram_client,
    )
    shift_report_flow = ShiftReportFlowService(
        report_store=InMemoryShiftReportStore(),
        section_store=InMemoryShiftReportSectionStore(),
        session_store=InMemoryShiftReportSessionStore(),
        telegram_client=telegram_client,
        identity_store=identity_store,
        audit_log=audit_log,
    )
    weekly_review_flow = WeeklyReviewFlowService(
        version_store=InMemoryWeeklyReviewVersionStore(),
        session_store=InMemoryWeeklyReviewSessionStore(),
        actuals_store=forecast_actuals,
        forecast_version_store=forecast_versions,
        identity_store=identity_store,
        telegram_client=telegram_client,
    )
    return CadenceTelegramWebhookHandler(
        settings=settings,
        gcs=InMemoryGcsClient(),
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
        identity_store=identity_store,
        chat_bindings=InMemoryChatBindingStore(),
        audit_log=audit_log,
        telegram_file_client=telegram_files,
        telegram_client=telegram_client,
        shift_report_flow=shift_report_flow,
        forecast_service=forecast_service,
        weekly_review_flow=weekly_review_flow,
        onboarding_service=onboarding_service,
    )
