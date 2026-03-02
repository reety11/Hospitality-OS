from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from hospo_os.action_hub.alerts import AlertStore, InMemoryAlertStore
from hospo_os.action_hub.attachments import (
    DEFAULT_ATTACHMENTS_ACL,
    AttachmentStore,
    resolve_attachments_bucket,
)
from hospo_os.action_hub.candidates import CandidateStore, InMemoryCandidateStore
from hospo_os.action_hub.messaging_bindings import (
    ChatBindingStore,
    InMemoryChatBindingStore,
)
from hospo_os.action_hub.source_messages import (
    InMemorySourceMessageStore,
    SourceMessage,
    SourceMessageStore,
)
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore, TaskDraftStore
from hospo_os.action_hub.task_extraction import (
    TaskDraftService,
    TaskExtractionInput,
    TaskExtractionSettings,
)
from hospo_os.action_hub.tasks import (
    InMemoryTaskMetaStore,
    InMemoryTaskStore,
    TaskMetaStore,
    TaskStore,
)
from hospo_os.action_hub.telegram_alerts import (
    AlertAssignSessionStore,
    CreateTaskSessionStore,
    HOME_CREATE_TASK_ACTION,
    HOME_HELP_ACTION,
    HomePanelStore,
    TelegramAlertsService,
    TelegramHomePanelService,
    build_home_panel_keyboard,
)
from hospo_os.action_hub.telegram_confirmation import (
    DraftConfirmationService,
    DraftEditSessionStore,
    GroupAckSettings,
)
from hospo_os.action_hub.telegram_inbox import TelegramInboxService
from hospo_os.action_hub.telegram_tasks import TaskUpdateSessionStore, TelegramTaskService
from hospo_os.action_hub.telegram_triage import (
    TelegramTriageService,
    TriageMergeSessionStore,
)
from hospo_os.agent_runs import InMemoryAgentRunStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore, InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError
from hospo_os.auth.rbac import RBACError, UserContext, assert_role_allowed
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.idempotency.store import (
    IdempotencyStore,
    build_provider_message_key,
    build_telegram_callback_key,
    build_telegram_update_key,
)
from hospo_os.llm.gemini import InMemoryLlmClient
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
from hospo_os.org_memory.chunking import InMemoryOrgMemoryChunkStore
from hospo_os.org_memory.config import get_effective_org_memory_config
from hospo_os.org_memory.documents import InMemoryOrgMemoryDocumentStore
from hospo_os.org_memory.embeddings import (
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingStore,
)
from hospo_os.org_memory.retrieval import (
    InMemoryOrgMemoryRetrievalLogStore,
    OrgMemoryRetrievalService,
)
from hospo_os.org_memory.telegram import OrgMemoryTelegramService
from hospo_os.storage.gcs import GcsClient, GcsObject, InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient, TelegramClient
from hospo_os.telegram.files import (
    TelegramApiFileClient,
    TelegramFileClient,
    TelegramFileClientError,
)
from hospo_os.telegram.media import store_telegram_media

TELEGRAM_SECRET_HEADER = "x-telegram-bot-api-secret-token"
DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_SECRET_ENV = "HOSPO_TELEGRAM_WEBHOOK_SECRET"
DEFAULT_GROUP_ACK_TEMPLATE = "Picked up - check DM to confirm."
DEFAULT_TELEGRAM_MODE = "tag_and_command"
DEFAULT_ATTACHMENT_TTL_SECONDS = 3600
DEFAULT_TELEGRAM_BOT_TOKEN_ENV = "HOSPO_TELEGRAM_BOT_TOKEN"

MESSAGE_KEYS = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
)
GROUP_CHAT_TYPES = ("group", "supergroup")
PolicyProvider = Callable[[str, str | None], Mapping[str, Any]]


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
    attachments_bucket: str = "hospo-attachments"
    attachments_acl: str = DEFAULT_ATTACHMENTS_ACL

    @classmethod
    def from_env(cls) -> "TelegramWebhookSettings":
        secret = os.environ.get(DEFAULT_SECRET_ENV, "dev-secret")
        bucket = os.environ.get(DEFAULT_RAW_BUCKET_ENV, "hospo-raw")
        attachments_bucket = resolve_attachments_bucket(bucket)
        attachments_acl = os.environ.get("HOSPO_GCS_ATTACHMENTS_ACL", DEFAULT_ATTACHMENTS_ACL)
        return cls(
            secret_token=secret,
            raw_bucket=bucket,
            attachments_bucket=attachments_bucket,
            attachments_acl=attachments_acl,
        )


@dataclass(frozen=True)
class TelegramCaptureSettings:
    enabled: bool
    mode: str
    bot_username: str | None
    group_ack: GroupAckSettings
    dm_confirmation_required: bool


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


@dataclass(frozen=True)
class TelegramAttachment:
    file_id: str
    content_type: str
    file_name: str | None


def _extract_attachments(message: Mapping[str, Any]) -> list[TelegramAttachment]:
    attachments: list[TelegramAttachment] = []
    photos = message.get("photo")
    if isinstance(photos, list) and photos:
        best_photo = _select_largest_photo(photos)
        file_id = _extract_id(best_photo, "file_id")
        if file_id:
            attachments.append(
                TelegramAttachment(
                    file_id=file_id,
                    content_type="image/jpeg",
                    file_name=None,
                )
            )
    document = message.get("document")
    if isinstance(document, Mapping):
        file_id = _extract_id(document, "file_id")
        if file_id:
            mime = document.get("mime_type")
            content_type = mime if isinstance(mime, str) and mime else "application/octet-stream"
            file_name = document.get("file_name")
            attachments.append(
                TelegramAttachment(
                    file_id=file_id,
                    content_type=content_type,
                    file_name=str(file_name) if isinstance(file_name, str) else None,
                )
            )
    return attachments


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


def _normalise_home_panel_text(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = text.strip().lower()
    if not cleaned:
        return None
    aliases = {
        "to-do": "todo",
        "to do": "todo",
        "todo": "todo",
        "my tasks": "todo",
        "mytasks": "todo",
        "inbox": "inbox",
        "create task": "create_task",
        "create": "create_task",
        "help": "help",
        "menu": "home",
        "home": "home",
        "action hub": "home",
    }
    return aliases.get(cleaned)


def _is_task_list_command(text: str | None) -> bool:
    if not text:
        return False
    parts = text.strip().split()
    if not parts:
        return False
    command = parts[0].split("@", 1)[0].lower()
    return command in {"/mytasks", "/todo"}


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
        draft_service: TaskDraftService | None = None,
        draft_store: TaskDraftStore | None = None,
        candidate_store: CandidateStore | None = None,
        task_store: TaskStore | None = None,
        task_meta_store: TaskMetaStore | None = None,
        alert_store: AlertStore | None = None,
        telegram_client: TelegramClient | None = None,
        telegram_file_client: TelegramFileClient | None = None,
        edit_sessions: DraftEditSessionStore | None = None,
        task_update_sessions: TaskUpdateSessionStore | None = None,
        triage_merge_sessions: TriageMergeSessionStore | None = None,
        alert_assign_sessions: AlertAssignSessionStore | None = None,
        home_panel_store: HomePanelStore | None = None,
        create_task_sessions: CreateTaskSessionStore | None = None,
        policy_provider: PolicyProvider | None = None,
        onboarding_service: TelegramOnboardingService | None = None,
        org_memory_service: OrgMemoryTelegramService | None = None,
    ) -> None:
        self._settings = settings
        self._gcs = gcs
        self._idempotency = idempotency
        self._source_messages = source_messages
        self._identity_store = identity_store
        self._chat_bindings = chat_bindings
        self._audit_log = audit_log
        self._draft_service = draft_service
        self._draft_store = draft_store
        self._candidate_store = candidate_store
        self._task_store = task_store
        self._task_meta_store = task_meta_store
        self._alert_store = alert_store
        self._telegram_client = telegram_client
        self._telegram_files = telegram_file_client
        self._edit_sessions = edit_sessions
        if task_update_sessions is None and task_store and telegram_client:
            task_update_sessions = TaskUpdateSessionStore()
        self._task_update_sessions = task_update_sessions
        if triage_merge_sessions is None and candidate_store and task_store and telegram_client:
            triage_merge_sessions = TriageMergeSessionStore()
        self._triage_merge_sessions = triage_merge_sessions
        if alert_assign_sessions is None and alert_store and telegram_client:
            alert_assign_sessions = AlertAssignSessionStore()
        self._alert_assign_sessions = alert_assign_sessions
        if home_panel_store is None and telegram_client:
            home_panel_store = HomePanelStore()
        self._home_panel_store = home_panel_store
        if create_task_sessions is None and telegram_client:
            create_task_sessions = CreateTaskSessionStore()
        self._create_task_sessions = create_task_sessions
        self._policy_provider = policy_provider
        self._onboarding_service = onboarding_service
        self._org_memory = org_memory_service
        self._confirmation = None
        self._task_delivery = None
        self._triage = None
        self._alerts = None
        self._home_panel = None
        self._inbox = None
        if (
            self._draft_store
            and self._task_store
            and self._task_meta_store
            and self._telegram_client
            and self._edit_sessions
        ):
            self._confirmation = DraftConfirmationService(
                draft_store=self._draft_store,
                task_store=self._task_store,
                task_meta_store=self._task_meta_store,
                telegram_client=self._telegram_client,
                audit_log=self._audit_log,
                edit_sessions=self._edit_sessions,
            )
        if self._task_store and self._telegram_client and self._task_update_sessions:
            self._task_delivery = TelegramTaskService(
                task_store=self._task_store,
                telegram_client=self._telegram_client,
                audit_log=self._audit_log,
                identity_store=self._identity_store,
                policy_provider=self._policy_provider,
                update_sessions=self._task_update_sessions,
            )
        if (
            self._candidate_store
            and self._task_store
            and self._task_meta_store
            and self._telegram_client
            and self._triage_merge_sessions
        ):
            self._triage = TelegramTriageService(
                candidate_store=self._candidate_store,
                task_store=self._task_store,
                task_meta_store=self._task_meta_store,
                telegram_client=self._telegram_client,
                audit_log=self._audit_log,
                identity_store=self._identity_store,
                policy_provider=self._policy_provider,
                merge_sessions=self._triage_merge_sessions,
            )
        if self._alert_store and self._telegram_client and self._alert_assign_sessions:
            self._alerts = TelegramAlertsService(
                alert_store=self._alert_store,
                task_store=self._task_store,
                task_meta_store=self._task_meta_store,
                telegram_client=self._telegram_client,
                audit_log=self._audit_log,
                identity_store=self._identity_store,
                policy_provider=self._policy_provider,
                assign_sessions=self._alert_assign_sessions,
            )
        if self._alert_store and self._telegram_client and self._home_panel_store:
            self._home_panel = TelegramHomePanelService(
                alert_store=self._alert_store,
                telegram_client=self._telegram_client,
                identity_store=self._identity_store,
                audit_log=self._audit_log,
                policy_provider=self._policy_provider,
                state_store=self._home_panel_store,
                create_task_sessions=self._create_task_sessions,
            )
        if self._telegram_client:
            self._inbox = TelegramInboxService(
                alert_store=self._alert_store,
                candidate_store=self._candidate_store,
                draft_store=self._draft_store,
                task_store=self._task_store,
                telegram_client=self._telegram_client,
                audit_log=self._audit_log,
                identity_store=self._identity_store,
                policy_provider=self._policy_provider,
            )

    @property
    def task_store(self) -> TaskStore | None:
        return self._task_store

    @property
    def candidate_store(self) -> CandidateStore | None:
        return self._candidate_store

    @property
    def draft_store(self) -> TaskDraftStore | None:
        return self._draft_store

    @property
    def audit_log(self) -> AuditLogStore:
        return self._audit_log

    @property
    def identity_store(self) -> IdentityStore:
        return self._identity_store

    @property
    def telegram_client(self) -> TelegramClient | None:
        return self._telegram_client

    @property
    def onboarding_service(self) -> TelegramOnboardingService | None:
        return self._onboarding_service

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
            raise TelegramWebhookPayloadError("Missing update_id")

        update_key = build_telegram_update_key(tenant_id, update_id)
        if not self._idempotency.check_and_record(update_key):
            return {"ok": True, "update_id": update_id, "deduped": True}

        raw_obj = self._store_raw_update(tenant_id, update_id, update)

        callback_query = update.get("callback_query")
        if isinstance(callback_query, Mapping):
            return self._handle_callback_update(
                tenant_id=tenant_id,
                update_id=update_id,
                raw_gcs_uri=raw_obj.gs_uri,
                callback_query=callback_query,
            )

        command_result: dict[str, Any] | None = None
        onboarding_result: dict[str, Any] | None = None
        block_actions = False
        allow_unbound_task_list = False
        resolved_site_id = site_id
        chat_type: str | None = None
        chat_id: str | None = None
        from_id: str | None = None
        text: str | None = None
        attachment_gcs_uris: list[str] = []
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
            allow_unbound_task_list = (
                whitelist_blocked and chat_type == "private" and _is_task_list_command(text)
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
            attachment_gcs_uris = self._store_telegram_attachments(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                update_id=update_id,
                message=message,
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
            if (
                onboarding_result.get("status") == "onboarded"
                and self._home_panel
                and from_id
                and (chat_id or from_id)
            ):
                home_panel = self._home_panel.send_home_panel(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    site_id=resolved_site_id,
                    include_keyboard=True,
                )
                if home_panel:
                    response["home_panel"] = home_panel
        action_result = None
        if messages and (not block_actions or allow_unbound_task_list):
            action_result = self._handle_action_hub_message(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                chat_type=chat_type,
                chat_id=chat_id,
                from_id=from_id,
                text=text,
                message=messages[0],
            )
        if action_result:
            response["action_hub"] = action_result
        return response

    def _handle_callback_update(
        self,
        *,
        tenant_id: str,
        update_id: str,
        raw_gcs_uri: str,
        callback_query: Mapping[str, Any],
    ) -> dict[str, Any]:
        callback_id = str(callback_query.get("id", "")).strip()
        if not callback_id:
            raise TelegramWebhookPayloadError("Missing callback_query.id")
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
        message_id = None
        if isinstance(message, Mapping):
            chat = message.get("chat")
            chat_id = _extract_id(chat) if isinstance(chat, Mapping) else None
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

        if self._should_block_unwhitelisted(
            tenant_id=tenant_id,
            site_id=None,
            telegram_user_id=actor_id,
        ):
            return {
                "ok": True,
                "update_id": update_id,
                "raw_gcs_uri": raw_gcs_uri,
                "callback": {"status": "ignored", "reason": "unbound_user"},
            }

        result: dict[str, Any] | None = None
        if isinstance(data, str) and self._org_memory:
            result = self._org_memory.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if (
            isinstance(data, str)
            and (result is None or result.get("status") == "ignored")
            and self._confirmation
        ):
            result = self._confirmation.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if (
            isinstance(data, str)
            and (result is None or result.get("status") == "ignored")
            and self._task_delivery
        ):
            result = self._task_delivery.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if (
            isinstance(data, str)
            and (result is None or result.get("status") == "ignored")
            and self._inbox
        ):
            result = self._inbox.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if (
            isinstance(data, str)
            and (result is None or result.get("status") == "ignored")
            and self._triage
        ):
            result = self._triage.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if (
            isinstance(data, str)
            and (result is None or result.get("status") == "ignored")
            and self._alerts
        ):
            result = self._alerts.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if (
            isinstance(data, str)
            and (result is None or result.get("status") == "ignored")
            and self._home_panel
        ):
            result = self._home_panel.handle_callback(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                callback_data=data,
            )
        if result is None:
            result = {"status": "ignored"}
        return {
            "ok": True,
            "update_id": update_id,
            "raw_gcs_uri": raw_gcs_uri,
            "callback": result,
        }

    def _handle_action_hub_message(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        chat_type: str | None,
        chat_id: str | None,
        from_id: str | None,
        text: str | None,
        message: SourceMessage,
    ) -> dict[str, Any] | None:
        if not from_id:
            return None

        if chat_type == "private" and text:
            home_action = _normalise_home_panel_text(text)
            if home_action == "todo" and self._task_delivery:
                return {
                    "command": self._task_delivery.handle_command(
                        tenant_id=tenant_id,
                        actor_id=from_id,
                        chat_id=chat_id or from_id,
                        site_id=site_id,
                        text="/todo",
                    )
                }
            if home_action == "inbox" and self._inbox:
                return {
                    "command": self._inbox.handle_command(
                        tenant_id=tenant_id,
                        actor_id=from_id,
                        chat_id=chat_id or from_id,
                        site_id=site_id,
                        text="/inbox",
                    )
                }
            if home_action in {"create_task", "help"} and self._home_panel:
                callback = HOME_CREATE_TASK_ACTION if home_action == "create_task" else HOME_HELP_ACTION
                result = self._home_panel.handle_callback(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    message_id=None,
                    callback_data=callback,
                    site_id=site_id,
                )
                if result:
                    return {"home_panel_action": result}
            if home_action == "home" and self._home_panel:
                home_panel = self._home_panel.send_home_panel(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    site_id=site_id,
                    include_keyboard=True,
                )
                if home_panel:
                    return {"home_panel": home_panel}
            if self._org_memory:
                org_memory_result = self._org_memory.handle_command(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    text=text,
                )
                if org_memory_result:
                    return {"org_memory": org_memory_result}
            if self._confirmation and self._edit_sessions:
                if self._edit_sessions.peek(tenant_id, from_id):
                    edit_result = self._confirmation.handle_edit_response(
                        tenant_id=tenant_id,
                        actor_id=from_id,
                        text=text,
                    )
                    if edit_result:
                        return {"edit": edit_result}
            if (
                self._create_task_sessions
                and self._draft_service
                and self._draft_store
                and self._confirmation
            ):
                session = self._create_task_sessions.peek(tenant_id, from_id)
                if session:
                    cleaned = text.strip()
                    if cleaned.lower() in {"/cancel", "cancel"}:
                        self._create_task_sessions.consume(tenant_id, from_id)
                        self._telegram_client.send_message(
                            chat_id=from_id, text="Create task cancelled."
                        )
                        return {"create_task": "cancelled"}
                    if not cleaned:
                        self._telegram_client.send_message(
                            chat_id=from_id, text="Task details cannot be empty."
                        )
                        return {"create_task": "invalid"}
                    self._create_task_sessions.consume(tenant_id, from_id)
                    resolved_site_id = session.site_id or site_id
                    capture = TaskExtractionInput(
                        tenant_id=tenant_id,
                        site_id=resolved_site_id,
                        source_type="telegram_dm_create",
                        source_record_id=str(message.provider_message_id),
                        raw_text=cleaned,
                        created_by_provider="telegram",
                        created_by_provider_user_id=from_id,
                    )
                    draft = self._draft_service.create_draft(capture)
                    confirmation = self._confirmation.send_confirmation(
                        draft=draft,
                        tagger_chat_id=from_id,
                        group_chat_id=None,
                        group_ack=GroupAckSettings(enabled=False, template=""),
                    )
                    return {"create_task": confirmation}
            if self._inbox:
                inbox_command = self._inbox.handle_command(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    site_id=site_id,
                    text=text,
                )
                if inbox_command:
                    return {"command": inbox_command}
            if self._triage:
                triage_update = self._triage.handle_update_response(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    text=text,
                )
                if triage_update:
                    return {"triage_update": triage_update}
            if self._alerts:
                alert_update = self._alerts.handle_update_response(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    text=text,
                )
                if alert_update:
                    return {"alert_update": alert_update}
            if self._task_delivery:
                update_result = self._task_delivery.handle_update_response(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    text=text,
                )
                if update_result:
                    return {"task_update": update_result}
            if self._task_delivery:
                command_result = self._task_delivery.handle_command(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    site_id=site_id,
                    text=text,
                )
                if command_result:
                    return {"command": command_result}
            if self._home_panel:
                home_panel = self._home_panel.send_home_panel(
                    tenant_id=tenant_id,
                    actor_id=from_id,
                    chat_id=chat_id or from_id,
                    site_id=site_id,
                )
                if home_panel:
                    return {"home_panel": home_panel}

        if not self._confirmation or not self._draft_service or not self._draft_store:
            return None

        capture_settings = self._resolve_capture_settings(tenant_id, site_id)
        if not capture_settings.enabled:
            return None
        if not _is_group_chat(chat_type):
            return None
        if not message.site_id or not message.chat_id:
            return None

        source_type = "telegram_tagged"
        source_record_id = message.provider_message_id
        if self._draft_store.find_by_source(tenant_id, source_type, source_record_id):
            return {"draft": "exists"}

        bot_username = capture_settings.bot_username
        if capture_settings.mode == "command_only":
            bot_username = None

        draft = self._draft_service.create_draft_from_tagged_message(
            message,
            bot_username=bot_username,
        )
        if not draft:
            return None

        confirmation = self._confirmation.send_confirmation(
            draft=draft,
            tagger_chat_id=from_id,
            group_chat_id=message.chat_id,
            group_ack=capture_settings.group_ack,
        )
        return {"draft_confirmation": confirmation}

    def _resolve_capture_settings(
        self, tenant_id: str, site_id: str | None
    ) -> TelegramCaptureSettings:
        policy: Mapping[str, Any] = {}
        if self._policy_provider:
            try:
                policy = self._policy_provider(tenant_id, site_id) or {}
            except Exception:
                policy = {}

        capture = policy.get("capture") if isinstance(policy, Mapping) else None
        capture = capture if isinstance(capture, Mapping) else {}
        telegram = capture.get("telegram") if isinstance(capture, Mapping) else None
        telegram = telegram if isinstance(telegram, Mapping) else {}

        enabled = bool(telegram.get("enabled", True))
        mode = str(telegram.get("mode", DEFAULT_TELEGRAM_MODE))
        bot_username = telegram.get("bot_username")
        if bot_username is not None:
            bot_username = str(bot_username)

        group_ack = telegram.get("group_ack") if isinstance(telegram, Mapping) else None
        group_ack = group_ack if isinstance(group_ack, Mapping) else {}
        group_ack_enabled = bool(group_ack.get("enabled", True))
        template = group_ack.get("template") or DEFAULT_GROUP_ACK_TEMPLATE
        group_ack_settings = GroupAckSettings(
            enabled=group_ack_enabled,
            template=str(template),
        )

        dm_confirmation = telegram.get("dm_confirmation") if isinstance(telegram, Mapping) else None
        dm_confirmation = dm_confirmation if isinstance(dm_confirmation, Mapping) else {}
        dm_required = bool(dm_confirmation.get("required", True))

        return TelegramCaptureSettings(
            enabled=enabled,
            mode=mode,
            bot_username=bot_username,
            group_ack=group_ack_settings,
            dm_confirmation_required=dm_required,
        )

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

    def _store_telegram_attachments(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        update_id: str,
        message: Mapping[str, Any],
    ) -> list[str]:
        if not self._telegram_files:
            return []
        attachments = _extract_attachments(message)
        if not attachments:
            return []
        stored_uris: list[str] = []
        for attachment in attachments:
            try:
                data = self._telegram_files.fetch_file(attachment.file_id)
            except TelegramFileClientError as exc:
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    actor_id=None,
                    action="telegram_attachment_store",
                    status="failed",
                    message=str(exc),
                    payload={
                        "provider": "telegram",
                        "update_id": update_id,
                        "file_id": attachment.file_id,
                    },
                )
                continue
            stored = store_telegram_media(
                gcs=self._gcs,
                bucket=self._settings.attachments_bucket,
                tenant_id=tenant_id,
                site_id=site_id,
                update_id=update_id,
                file_id=attachment.file_id,
                data=data,
                content_type=attachment.content_type,
                signed_url_ttl_seconds=DEFAULT_ATTACHMENT_TTL_SECONDS,
                acl=self._settings.attachments_acl,
            )
            stored_uris.append(stored.gs_uri)
        return stored_uris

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
    bot_token = os.environ.get(DEFAULT_TELEGRAM_BOT_TOKEN_ENV)
    audit_log = InMemoryAuditLogStore()
    draft_store = InMemoryTaskDraftStore()
    candidate_store = InMemoryCandidateStore()
    task_store = InMemoryTaskStore()
    task_meta_store = InMemoryTaskMetaStore()
    alert_store = InMemoryAlertStore()
    telegram_client = InMemoryTelegramClient()
    edit_sessions = DraftEditSessionStore()
    task_update_sessions = TaskUpdateSessionStore()
    gcs = InMemoryGcsClient()
    identity_store = IdentityStore()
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
    attachment_store = AttachmentStore(
        gcs=gcs,
        bucket=settings.attachments_bucket,
        acl=settings.attachments_acl,
    )
    telegram_files: TelegramFileClient | None = None
    if bot_token:
        telegram_files = TelegramApiFileClient(bot_token)
    draft_settings = TaskExtractionSettings(
        enabled=False,
        max_output_tokens=200,
        require_human_confirmation=True,
        max_json_repair_attempts=0,
        draft_expiry_days=1,
    )
    draft_service = TaskDraftService(
        llm_client=InMemoryLlmClient([]),
        draft_store=draft_store,
        agent_runs=InMemoryAgentRunStore(),
        audit_log=audit_log,
        settings=draft_settings,
        attachment_store=attachment_store,
    )
    org_memory_chunk_store = InMemoryOrgMemoryChunkStore()
    org_memory_embedding_store = InMemoryOrgMemoryEmbeddingStore()
    org_memory_retrieval_log = InMemoryOrgMemoryRetrievalLogStore()
    org_memory_retrieval = OrgMemoryRetrievalService(
        embedding_client=InMemoryEmbeddingClient(),
        embedding_store=org_memory_embedding_store,
        chunk_store=org_memory_chunk_store,
        retrieval_log_store=org_memory_retrieval_log,
    )
    org_memory_docs = InMemoryOrgMemoryDocumentStore()
    org_memory_service = OrgMemoryTelegramService(
        telegram_client=telegram_client,
        identity_store=identity_store,
        retrieval_service=org_memory_retrieval,
        document_store=org_memory_docs,
        gcs=gcs,
        config_provider=get_effective_org_memory_config,
        llm_client=None,
        candidate_store=candidate_store,
        task_draft_store=draft_store,
    )
    return TelegramWebhookHandler(
        settings=settings,
        gcs=gcs,
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
        identity_store=identity_store,
        chat_bindings=InMemoryChatBindingStore(),
        audit_log=audit_log,
        draft_service=draft_service,
        draft_store=draft_store,
        candidate_store=candidate_store,
        task_store=task_store,
        task_meta_store=task_meta_store,
        alert_store=alert_store,
        telegram_client=telegram_client,
        telegram_file_client=telegram_files,
        edit_sessions=edit_sessions,
        task_update_sessions=task_update_sessions,
        onboarding_service=onboarding_service,
        org_memory_service=org_memory_service,
    )
