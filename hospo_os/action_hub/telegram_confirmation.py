from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from hospo_os.action_hub.task_drafts import (
    TaskDraft,
    TaskDraftStore,
    expire_draft,
    is_draft_expired,
)
from hospo_os.action_hub.tasks import (
    Task,
    TaskMetaStore,
    TaskStore,
    build_task_from_draft,
    build_task_meta_from_draft,
)
from hospo_os.action_hub.telegram_tasks import build_task_update_buttons
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

CONFIRM_ACTION = "draft_confirm"
EDIT_ACTION = "draft_edit"
CANCEL_ACTION = "draft_cancel"


@dataclass(frozen=True)
class GroupAckSettings:
    enabled: bool
    template: str


@dataclass(frozen=True)
class DraftEditSession:
    tenant_id: str
    actor_id: str
    draft_id: str
    started_at: datetime


class DraftEditSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], DraftEditSession] = {}

    def start(self, session: DraftEditSession) -> DraftEditSession:
        key = (session.tenant_id, session.actor_id)
        self._sessions[key] = session
        return session

    def consume(self, tenant_id: str, actor_id: str) -> DraftEditSession | None:
        key = (tenant_id, actor_id)
        return self._sessions.pop(key, None)

    def peek(self, tenant_id: str, actor_id: str) -> DraftEditSession | None:
        return self._sessions.get((tenant_id, actor_id))


class DraftConfirmationService:
    def __init__(
        self,
        *,
        draft_store: TaskDraftStore,
        task_store: TaskStore,
        task_meta_store: TaskMetaStore,
        telegram_client: TelegramClient,
        audit_log: AuditLogStore,
        edit_sessions: DraftEditSessionStore,
    ) -> None:
        self._draft_store = draft_store
        self._task_store = task_store
        self._task_meta_store = task_meta_store
        self._telegram = telegram_client
        self._audit_log = audit_log
        self._edit_sessions = edit_sessions

    def send_confirmation(
        self,
        *,
        draft: TaskDraft,
        tagger_chat_id: str,
        group_chat_id: str | None,
        group_ack: GroupAckSettings,
    ) -> dict[str, Any]:
        preview = build_task_card_preview(draft)
        buttons = build_confirmation_buttons(draft.draft_id)
        dm_message = self._telegram.send_message(
            chat_id=tagger_chat_id,
            text=preview,
            reply_markup=buttons,
        )
        ack_message = None
        if group_ack.enabled and group_chat_id:
            ack_message = self._telegram.send_message(
                chat_id=group_chat_id,
                text=group_ack.template,
            )
        self._log_audit(
            tenant_id=draft.tenant_id,
            site_id=draft.site_id,
            actor_id=draft.created_by_provider_user_id,
            action="draft_confirmation_sent",
            status="success",
            message=None,
            payload={
                "draft_id": draft.draft_id,
                "dm_message_id": dm_message.message_id,
                "group_ack_message_id": ack_message.message_id if ack_message else None,
            },
        )
        return {
            "draft_id": draft.draft_id,
            "dm_message_id": dm_message.message_id,
            "group_ack_message_id": ack_message.message_id if ack_message else None,
        }

    def handle_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        callback_data: str,
    ) -> dict[str, Any]:
        action, draft_id = _parse_callback_data(callback_data)
        if not action or not draft_id:
            return {"status": "ignored", "reason": "invalid_callback"}

        draft = self._draft_store.get(tenant_id, draft_id)
        if not draft:
            self._send_dm(actor_id, "Draft not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action=action,
                status="not_found",
                message="Draft not found",
                payload={"draft_id": draft_id},
            )
            return {"status": "not_found", "draft_id": draft_id}

        now = datetime.now(timezone.utc)
        if is_draft_expired(draft, now):
            expired = draft
            if draft.status != "expired":
                expired = expire_draft(draft)
                self._draft_store.update(expired)
                self._log_audit(
                    tenant_id=expired.tenant_id,
                    site_id=expired.site_id,
                    actor_id=actor_id,
                    action="draft_expired",
                    status="success",
                    message=None,
                    payload={
                        "draft_id": expired.draft_id,
                        "expires_at": expired.expires_at.isoformat(),
                        "trigger": "callback",
                        "callback_action": action,
                    },
                )
            if chat_id and message_id:
                self._edit_confirmation_message(chat_id, message_id, "Draft expired.")
            else:
                self._send_dm(actor_id, "Draft expired.")
            return {"status": "expired", "draft_id": expired.draft_id}

        if actor_id and draft.created_by_provider_user_id:
            if actor_id != draft.created_by_provider_user_id:
                self._send_dm(actor_id, "Only the original requester can confirm this draft.")
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=draft.site_id,
                    actor_id=actor_id,
                    action=action,
                    status="denied",
                    message="Actor mismatch",
                    payload={"draft_id": draft.draft_id},
                )
                return {"status": "denied", "draft_id": draft.draft_id}

        if action == CONFIRM_ACTION:
            return self._confirm_draft(draft, actor_id, chat_id, message_id)
        if action == CANCEL_ACTION:
            return self._cancel_draft(draft, actor_id, chat_id, message_id)
        if action == EDIT_ACTION:
            return self._start_edit(draft, actor_id)

        return {"status": "ignored", "reason": "unknown_action"}

    def handle_edit_response(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        text: str,
    ) -> dict[str, Any] | None:
        session = self._edit_sessions.consume(tenant_id, actor_id)
        if not session:
            return None

        draft = self._draft_store.get(tenant_id, session.draft_id)
        if not draft:
            self._send_dm(actor_id, "Draft not found.")
            return {"status": "not_found"}
        now = datetime.now(timezone.utc)
        if is_draft_expired(draft, now):
            expired = draft
            if draft.status != "expired":
                expired = expire_draft(draft)
                self._draft_store.update(expired)
                self._log_audit(
                    tenant_id=expired.tenant_id,
                    site_id=expired.site_id,
                    actor_id=actor_id,
                    action="draft_expired",
                    status="success",
                    message=None,
                    payload={
                        "draft_id": expired.draft_id,
                        "expires_at": expired.expires_at.isoformat(),
                        "trigger": "edit_session",
                    },
                )
            self._send_dm(actor_id, "Draft expired.")
            return {"status": "expired", "draft_id": expired.draft_id}

        title, summary = _parse_edit_text(text)
        updated_payload = dict(draft.draft_task_json)
        if title:
            updated_payload["title"] = title
        if summary is not None:
            updated_payload["summary"] = summary
        updated_payload["requires_operator_edit"] = False
        updated_payload["last_edited_at"] = datetime.now(timezone.utc).isoformat()

        updated = TaskDraft(
            tenant_id=draft.tenant_id,
            draft_id=draft.draft_id,
            site_id=draft.site_id,
            created_by_provider=draft.created_by_provider,
            created_by_provider_user_id=draft.created_by_provider_user_id,
            source_type=draft.source_type,
            source_record_id=draft.source_record_id,
            draft_task_json=updated_payload,
            status=draft.status,
            created_at=draft.created_at,
            expires_at=draft.expires_at,
        )
        self._draft_store.update(updated)
        preview = build_task_card_preview(updated)
        buttons = build_confirmation_buttons(updated.draft_id)
        self._telegram.send_message(
            chat_id=actor_id,
            text=preview,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=updated.site_id,
            actor_id=actor_id,
            action="draft_edited",
            status="success",
            message=None,
            payload={"draft_id": updated.draft_id},
        )
        return {"status": "updated", "draft_id": updated.draft_id}

    def _confirm_draft(
        self,
        draft: TaskDraft,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
    ) -> dict[str, Any]:
        if draft.status == "cancelled":
            self._edit_confirmation_message(chat_id, message_id, "Draft already cancelled.")
            return {"status": "cancelled", "draft_id": draft.draft_id}

        task = self._task_store.find_by_draft(draft.tenant_id, draft.draft_id)
        if not task:
            task = build_task_from_draft(
                draft,
                assigned_to_provider_user_id=actor_id,
            )
            self._task_store.create(task)
            meta = build_task_meta_from_draft(
                draft,
                task_id=task.task_id,
                routing_reason="draft_confirm",
            )
            self._task_meta_store.upsert(meta)

        updated = TaskDraft(
            tenant_id=draft.tenant_id,
            draft_id=draft.draft_id,
            site_id=draft.site_id,
            created_by_provider=draft.created_by_provider,
            created_by_provider_user_id=draft.created_by_provider_user_id,
            source_type=draft.source_type,
            source_record_id=draft.source_record_id,
            draft_task_json=draft.draft_task_json,
            status="confirmed",
            created_at=draft.created_at,
            expires_at=draft.expires_at,
        )
        self._draft_store.update(updated)
        self._edit_confirmation_message(chat_id, message_id, "Task created.")
        if actor_id:
            self._telegram.send_message(
                chat_id=actor_id,
                text=build_task_card(task),
                reply_markup=build_task_update_buttons(task.task_id),
            )
        self._log_audit(
            tenant_id=draft.tenant_id,
            site_id=draft.site_id,
            actor_id=actor_id,
            action="draft_confirmed",
            status="success",
            message=None,
            payload={"draft_id": draft.draft_id, "task_id": task.task_id},
        )
        return {"status": "confirmed", "draft_id": draft.draft_id, "task_id": task.task_id}

    def _cancel_draft(
        self,
        draft: TaskDraft,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
    ) -> dict[str, Any]:
        if draft.status == "confirmed":
            self._edit_confirmation_message(chat_id, message_id, "Draft already confirmed.")
            return {"status": "confirmed", "draft_id": draft.draft_id}

        updated = TaskDraft(
            tenant_id=draft.tenant_id,
            draft_id=draft.draft_id,
            site_id=draft.site_id,
            created_by_provider=draft.created_by_provider,
            created_by_provider_user_id=draft.created_by_provider_user_id,
            source_type=draft.source_type,
            source_record_id=draft.source_record_id,
            draft_task_json=draft.draft_task_json,
            status="cancelled",
            created_at=draft.created_at,
            expires_at=draft.expires_at,
        )
        self._draft_store.update(updated)
        self._edit_confirmation_message(chat_id, message_id, "Draft cancelled.")
        self._log_audit(
            tenant_id=draft.tenant_id,
            site_id=draft.site_id,
            actor_id=actor_id,
            action="draft_cancelled",
            status="success",
            message=None,
            payload={"draft_id": draft.draft_id},
        )
        return {"status": "cancelled", "draft_id": draft.draft_id}

    def _start_edit(self, draft: TaskDraft, actor_id: str | None) -> dict[str, Any]:
        if draft.status != "pending_confirm":
            if actor_id:
                self._send_dm(actor_id, "This draft can no longer be edited.")
            return {"status": "invalid_state"}

        if actor_id:
            session = DraftEditSession(
                tenant_id=draft.tenant_id,
                actor_id=actor_id,
                draft_id=draft.draft_id,
                started_at=datetime.now(timezone.utc),
            )
            self._edit_sessions.start(session)
            self._send_dm(
                actor_id,
                "Reply with updated task text. Use two lines for title and summary.",
            )
        self._log_audit(
            tenant_id=draft.tenant_id,
            site_id=draft.site_id,
            actor_id=actor_id,
            action="draft_edit_prompt",
            status="success",
            message=None,
            payload={"draft_id": draft.draft_id},
        )
        return {"status": "prompted", "draft_id": draft.draft_id}

    def _send_dm(self, actor_id: str | None, text: str) -> None:
        if not actor_id:
            return
        self._telegram.send_message(chat_id=actor_id, text=text)

    def _edit_confirmation_message(
        self,
        chat_id: str | None,
        message_id: str | None,
        text: str,
    ) -> None:
        if not chat_id or not message_id:
            return
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=None,
        )

    def _log_audit(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        action: str,
        status: str,
        message: str | None,
        payload: dict[str, Any],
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


def build_confirmation_buttons(draft_id: str) -> list[list[TelegramInlineButton]]:
    return [
        [
            TelegramInlineButton(
                text="Confirm Create",
                callback_data=f"{CONFIRM_ACTION}:{draft_id}",
            ),
            TelegramInlineButton(text="Edit", callback_data=f"{EDIT_ACTION}:{draft_id}"),
            TelegramInlineButton(text="Cancel", callback_data=f"{CANCEL_ACTION}:{draft_id}"),
        ]
    ]


def build_task_card_preview(draft: TaskDraft) -> str:
    payload = draft.draft_task_json
    title = payload.get("title") or "Task requires review"
    summary = payload.get("summary") or ""
    severity = payload.get("suggested_severity") or "P2"
    due_date = payload.get("suggested_due_date")
    due_time = payload.get("suggested_due_time_local")
    assigned_role = payload.get("suggested_assigned_role")

    lines = ["Task Draft (pending confirmation)", f"Title: {title}"]
    if summary:
        lines.append(f"Summary: {summary}")
    lines.append(f"Severity: {severity}")
    if due_date:
        due_line = f"Due: {due_date}"
        if due_time:
            due_line = f"{due_line} {due_time}"
        lines.append(due_line)
    if assigned_role:
        lines.append(f"Suggested assignee: {assigned_role}")
    lines.append(f"Draft ID: {draft.draft_id}")
    return "\n".join(lines)


def build_task_card(task: Task) -> str:
    lines = ["Task Assigned", f"Title: {task.title}", f"Severity: {task.severity}"]
    if task.summary:
        lines.append(f"Summary: {task.summary}")
    if task.due_date:
        due_line = f"Due: {task.due_date}"
        if task.due_time_local:
            due_line = f"{due_line} {task.due_time_local}"
        lines.append(due_line)
    else:
        lines.append("Due: TBD")
    evidence_links = _extract_evidence_links(task)
    if evidence_links:
        lines.append("Evidence:")
        lines.extend(f"- {link}" for link in evidence_links)
    evidence_excerpt = task.metadata.get("evidence_excerpt")
    if isinstance(evidence_excerpt, str) and evidence_excerpt:
        lines.append(f"Evidence excerpt: {evidence_excerpt}")
    if task.assigned_role:
        lines.append(f"Assignee: {task.assigned_role}")
    lines.append(f"Task ID: {task.task_id}")
    return "\n".join(lines)


def _extract_evidence_links(task: Task) -> list[str]:
    cleaned: list[str] = []
    raw = task.metadata.get("evidence_links")
    if isinstance(raw, list):
        for item in raw:
            if item is None:
                continue
            value = str(item).strip()
            if value:
                cleaned.append(value)
    bundle = task.metadata.get("evidence_bundle")
    if isinstance(bundle, dict):
        links = bundle.get("evidence_links")
        if isinstance(links, list):
            for item in links:
                if not isinstance(item, dict):
                    continue
                uri = item.get("uri")
                if isinstance(uri, str) and uri.strip():
                    cleaned.append(uri.strip())
    return list(dict.fromkeys(cleaned))


def _parse_callback_data(callback_data: str) -> tuple[str | None, str | None]:
    parts = callback_data.split(":", 1)
    if len(parts) != 2:
        return None, None
    action = parts[0].strip()
    draft_id = parts[1].strip()
    if not action or not draft_id:
        return None, None
    return action, draft_id


def _parse_edit_text(text: str) -> tuple[str, str | None]:
    cleaned = text.strip()
    if not cleaned:
        return "", None

    lowered = cleaned.lower()
    if "title:" in lowered or "summary:" in lowered:
        title = ""
        summary = ""
        for line in cleaned.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "title":
                title = value
            elif key == "summary":
                summary = value
        return title or cleaned, summary or ""

    lines = cleaned.splitlines()
    if len(lines) == 1:
        return lines[0], ""
    title = lines[0].strip()
    summary = "\n".join(line.strip() for line in lines[1:]).strip()
    return title, summary
