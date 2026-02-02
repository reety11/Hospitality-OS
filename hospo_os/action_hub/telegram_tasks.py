from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from hospo_os.action_hub.history_links import (
    HistoryLinkSettings,
    build_task_history_link,
    history_settings_from_policy,
)
from hospo_os.action_hub.tasks import Task, TaskStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.auth.rbac import normalize_role
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton
from hospo_os.telegram.message_builder import shared_builder

TASK_UPDATE_ACTION = "task_update"
TASK_REASSIGN_ACTION = "task_reassign_request"
LIST_PAGE_ACTION = "list_page"
TASK_UNDO_ACTION = "task_undo"
TASK_HISTORY_ACTION = "task_history"
TASKS_OPEN_ACTION = "tasks_open"

TASK_LIST_KIND = "mytasks"

TASK_COMPLETE = "complete"
TASK_BLOCKED = "blocked"
TASK_ADD_UPDATE = "add_update"

DEFAULT_TASK_LIST_PAGE_SIZE = 5
DEFAULT_TASK_LIST_MAX_PAGES = 20

OPEN_STATUSES = {"open", "in_progress", "blocked"}


@dataclass(frozen=True)
class TaskListSettings:
    page_size: int
    max_pages: int


@dataclass(frozen=True)
class TaskUpdateSession:
    tenant_id: str
    actor_id: str
    task_id: str
    kind: str
    started_at: datetime


class TaskUpdateSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], TaskUpdateSession] = {}

    def start(self, session: TaskUpdateSession) -> TaskUpdateSession:
        key = (session.tenant_id, session.actor_id)
        self._sessions[key] = session
        return session

    def consume(self, tenant_id: str, actor_id: str) -> TaskUpdateSession | None:
        key = (tenant_id, actor_id)
        return self._sessions.pop(key, None)

    def peek(self, tenant_id: str, actor_id: str) -> TaskUpdateSession | None:
        return self._sessions.get((tenant_id, actor_id))


@dataclass(frozen=True)
class TaskUndoSession:
    tenant_id: str
    actor_id: str
    task_id: str
    created_at: datetime
    expires_at: datetime


class TaskUndoSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str, str], TaskUndoSession] = {}

    def start(self, session: TaskUndoSession) -> TaskUndoSession:
        self._sessions[(session.tenant_id, session.actor_id, session.task_id)] = session
        return session

    def consume(self, tenant_id: str, actor_id: str, task_id: str) -> TaskUndoSession | None:
        return self._sessions.pop((tenant_id, actor_id, task_id), None)

    def peek(self, tenant_id: str, actor_id: str, task_id: str) -> TaskUndoSession | None:
        return self._sessions.get((tenant_id, actor_id, task_id))


class TelegramTaskService:
    def __init__(
        self,
        *,
        task_store: TaskStore,
        telegram_client: TelegramClient,
        audit_log: AuditLogStore,
        identity_store: IdentityStore,
        policy_provider: Callable[[str, str | None], Mapping[str, Any]] | None,
        update_sessions: TaskUpdateSessionStore,
        undo_sessions: TaskUndoSessionStore | None = None,
    ) -> None:
        self._task_store = task_store
        self._telegram = telegram_client
        self._audit_log = audit_log
        self._identity_store = identity_store
        self._policy_provider = policy_provider
        self._update_sessions = update_sessions
        self._undo_sessions = undo_sessions or TaskUndoSessionStore()

    def send_task_card(self, *, task: Task, assignee_chat_id: str) -> None:
        text = build_task_card(task)
        buttons = build_task_update_buttons(task.task_id)
        self._telegram.send_message(chat_id=assignee_chat_id, text=text, reply_markup=buttons)

    def handle_command(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        site_id: str | None,
        text: str,
    ) -> dict[str, Any] | None:
        if not actor_id or not chat_id:
            return None
        command = _task_list_command(text)
        if not command:
            return None
        return self._send_task_list(
            tenant_id=tenant_id,
            actor_id=actor_id,
            chat_id=chat_id,
            site_id=site_id,
            command=command,
        )

    def handle_update_response(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        text: str,
    ) -> dict[str, Any] | None:
        session = self._update_sessions.peek(tenant_id, actor_id)
        if not session:
            return None
        cleaned = text.strip()
        if not cleaned:
            self._telegram.send_message(chat_id=actor_id, text="Update cannot be empty.")
            return {"status": "invalid", "reason": "empty_update"}
        session = self._update_sessions.consume(tenant_id, actor_id)
        task = self._task_store.get(tenant_id, session.task_id)
        if not task:
            self._telegram.send_message(chat_id=actor_id, text="Task not found.")
            return {"status": "not_found", "task_id": session.task_id}

        if session.kind == TASK_ADD_UPDATE:
            updated = self._append_task_update(
                task=task,
                actor_id=actor_id,
                update_text=cleaned,
            )
            self._task_store.update(updated)
            self._telegram.send_message(chat_id=actor_id, text="Update added.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_update_added",
                status="success",
                message=None,
                payload={"task_id": task.task_id, "update_text": cleaned},
            )
            return {"status": "updated", "task_id": task.task_id}

        if session.kind == TASK_REASSIGN_ACTION:
            reason, suggested_role = _parse_reassign_text(cleaned)
            if not reason:
                self._telegram.send_message(
                    chat_id=actor_id,
                    text="Please include a reason for reassignment.",
                )
                self._update_sessions.start(session)
                return {"status": "invalid", "reason": "missing_reason"}
            updated = self._append_reassign_request(
                task=task,
                actor_id=actor_id,
                reason=reason,
                suggested_role=suggested_role,
            )
            self._task_store.update(updated)
            self._notify_triage_owner(
                tenant_id=tenant_id,
                task=updated,
                actor_id=actor_id,
                reason=reason,
                suggested_role=suggested_role,
            )
            self._telegram.send_message(chat_id=actor_id, text="Reassign request sent.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_reassign_requested",
                status="success",
                message=None,
                payload={
                    "task_id": task.task_id,
                    "reason": reason,
                    "suggested_role": suggested_role,
                },
            )
            return {"status": "requested", "task_id": task.task_id}

        return None

    def handle_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        callback_data: str,
    ) -> dict[str, Any] | None:
        if not callback_data:
            return None
        parts = callback_data.split(":")
        action = parts[0] if parts else ""
        if action == TASK_UPDATE_ACTION and len(parts) == 3:
            task_id = parts[1].strip()
            update_action = parts[2].strip()
            return self._handle_task_update_action(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task_id=task_id,
                update_action=update_action,
            )
        if action == TASK_REASSIGN_ACTION and len(parts) == 2:
            task_id = parts[1].strip()
            return self._handle_reassign_prompt(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task_id=task_id,
            )
        if action == TASK_UNDO_ACTION and len(parts) == 2:
            task_id = parts[1].strip()
            return self._handle_task_undo(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task_id=task_id,
            )
        if action == TASK_HISTORY_ACTION and len(parts) == 2:
            task_id = parts[1].strip()
            return self._handle_task_history(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task_id=task_id,
            )
        if action == TASKS_OPEN_ACTION:
            return self._send_task_list(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                site_id=None,
                command=TASKS_OPEN_ACTION,
            )
        if action == LIST_PAGE_ACTION and len(parts) == 3:
            kind = parts[1].strip()
            page_str = parts[2].strip()
            if kind != TASK_LIST_KIND:
                return {"status": "ignored"}
            page = _safe_int(page_str, default=1)
            return self._handle_list_page(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                page=page,
            )
        return None

    def _handle_task_update_action(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        task_id: str,
        update_action: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        task = self._task_store.get(tenant_id, task_id)
        if not task:
            self._telegram.send_message(chat_id=actor_id, text="Task not found.")
            return {"status": "not_found", "task_id": task_id}
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding or not self._actor_can_update(task, actor_id, binding):
            self._telegram.send_message(chat_id=actor_id, text="You are not assigned to this task.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_update",
                status="denied",
                message="Actor not assigned",
                payload={"task_id": task_id, "update_action": update_action},
            )
            return {"status": "denied", "task_id": task_id}

        if update_action == TASK_COMPLETE:
            updated = self._update_task_status(task, actor_id, "completed")
            self._task_store.update(updated)
            self._send_task_completion_confirmation(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task=updated,
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_completed",
                status="success",
                message=None,
                payload={"task_id": task_id},
            )
            return {"status": "completed", "task_id": task_id}

        if update_action == TASK_BLOCKED:
            updated = self._update_task_status(task, actor_id, "blocked")
            self._task_store.update(updated)
            self._telegram.send_message(chat_id=actor_id, text="Task marked blocked.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_blocked",
                status="success",
                message=None,
                payload={"task_id": task_id},
            )
            return {"status": "blocked", "task_id": task_id}

        if update_action == TASK_ADD_UPDATE:
            session = TaskUpdateSession(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task_id=task_id,
                kind=TASK_ADD_UPDATE,
                started_at=datetime.now(timezone.utc),
            )
            self._update_sessions.start(session)
            self._telegram.send_message(chat_id=actor_id, text="Reply with your task update.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_update_prompt",
                status="success",
                message=None,
                payload={"task_id": task_id},
            )
            return {"status": "prompted", "task_id": task_id}

        return {"status": "ignored", "task_id": task_id}

    def _handle_task_undo(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        task_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        session = self._undo_sessions.consume(tenant_id, actor_id, task_id)
        if not session:
            self._telegram.send_message(chat_id=actor_id, text="Undo is no longer available.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="task_undo",
                status="expired",
                message="Undo session missing",
                payload={"task_id": task_id},
            )
            return {"status": "expired", "task_id": task_id}
        now = datetime.now(timezone.utc)
        if now > session.expires_at:
            self._telegram.send_message(chat_id=actor_id, text="Undo window has expired.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="task_undo",
                status="expired",
                message="Undo window expired",
                payload={"task_id": task_id},
            )
            return {"status": "expired", "task_id": task_id}
        task = self._task_store.get(tenant_id, task_id)
        if not task:
            self._telegram.send_message(chat_id=actor_id, text="Task not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="task_undo",
                status="not_found",
                message="Task missing",
                payload={"task_id": task_id},
            )
            return {"status": "not_found", "task_id": task_id}
        if task.status != "completed":
            self._telegram.send_message(chat_id=actor_id, text="Task is not completed.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_undo",
                status="invalid",
                message="Task not completed",
                payload={"task_id": task_id, "status": task.status},
            )
            return {"status": "invalid", "task_id": task_id}
        updated = self._update_task_status(task, actor_id, "open")
        self._task_store.update(updated)
        self._telegram.send_message(chat_id=actor_id, text="Undo applied. Task reopened.")
        self._log_audit(
            tenant_id=tenant_id,
            site_id=task.site_id,
            actor_id=actor_id,
            action="task_undo",
            status="success",
            message=None,
            payload={"task_id": task_id, "restored_status": "open"},
        )
        return {"status": "reopened", "task_id": task_id}

    def _handle_task_history(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        task_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        task = self._task_store.get(tenant_id, task_id)
        if not task:
            self._telegram.send_message(chat_id=actor_id, text="Task not found.")
            return {"status": "not_found", "task_id": task_id}
        link = build_task_history_link(
            task_id=task.task_id,
            tenant_id=tenant_id,
            site_id=task.site_id,
        )
        self._telegram.send_message(chat_id=actor_id, text=f"View history (web): {link}")
        return {"status": "sent", "task_id": task_id}

    def _handle_reassign_prompt(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        task_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        task = self._task_store.get(tenant_id, task_id)
        if not task:
            self._telegram.send_message(chat_id=actor_id, text="Task not found.")
            return {"status": "not_found", "task_id": task_id}
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding or not self._actor_can_update(task, actor_id, binding):
            self._telegram.send_message(chat_id=actor_id, text="You are not assigned to this task.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="task_reassign_request",
                status="denied",
                message="Actor not assigned",
                payload={"task_id": task_id},
            )
            return {"status": "denied", "task_id": task_id}
        session = TaskUpdateSession(
            tenant_id=tenant_id,
            actor_id=actor_id,
            task_id=task_id,
            kind=TASK_REASSIGN_ACTION,
            started_at=datetime.now(timezone.utc),
        )
        self._update_sessions.start(session)
        self._telegram.send_message(
            chat_id=actor_id,
            text=(
                "Reply with the reassignment reason. Optionally add a line "
                "'Role: <suggested role>'."
            ),
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=task.site_id,
            actor_id=actor_id,
            action="task_reassign_prompt",
            status="success",
            message=None,
            payload={"task_id": task_id},
        )
        return {"status": "prompted", "task_id": task_id}

    def _handle_list_page(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        page: int,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id or not message_id:
            return {"status": "ignored"}
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text=shared_builder().prepare("Please complete onboarding before using /mytasks."),
            )
            return {"status": "denied"}
        resolved_site_id = _default_site(binding)
        settings = self._resolve_task_list_settings(tenant_id, resolved_site_id)
        tasks = self._list_tasks_for_binding(tenant_id, binding)
        text, buttons, page_info = render_task_list(tasks, page, settings)
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="task_list_page",
            status="success",
            message=None,
            payload={"page": page_info["page"], "total_pages": page_info["total_pages"]},
        )
        return {"status": "updated", **page_info}

    def _send_task_list(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        chat_id: str,
        site_id: str | None,
        command: str,
    ) -> dict[str, Any]:
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text=shared_builder().prepare(
                    f"Please complete onboarding before using {command}."
                ),
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=actor_id,
                action="task_list",
                status="denied",
                message="User not onboarded",
                payload={"command": command},
            )
            return {"command": command.lstrip("/"), "status": "denied"}

        resolved_site_id = site_id or _default_site(binding)
        settings = self._resolve_task_list_settings(tenant_id, resolved_site_id)
        tasks = self._list_tasks_for_binding(tenant_id, binding)
        page = 1
        text, buttons, page_info = render_task_list(tasks, page, settings)
        message = self._telegram.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="task_list",
            status="success",
            message=None,
            payload={
                "command": command,
                "page": page,
                "page_size": settings.page_size,
                "total_tasks": len(tasks),
                "total_pages": page_info["total_pages"],
                "message_id": message.message_id,
            },
        )
        return {"command": command.lstrip("/"), "status": "sent", **page_info}

    def _resolve_task_list_settings(self, tenant_id: str, site_id: str | None) -> TaskListSettings:
        policy: Mapping[str, Any] = {}
        if self._policy_provider:
            try:
                policy = self._policy_provider(tenant_id, site_id) or {}
            except Exception:
                policy = {}
        return task_list_settings_from_policy(policy)

    def _resolve_history_settings(self, tenant_id: str, site_id: str | None) -> HistoryLinkSettings:
        policy: Mapping[str, Any] = {}
        if self._policy_provider:
            try:
                policy = self._policy_provider(tenant_id, site_id) or {}
            except Exception:
                policy = {}
        return history_settings_from_policy(policy)

    def _resolve_binding(self, tenant_id: str, actor_id: str) -> UserBinding | None:
        try:
            return self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            return None

    def _list_tasks_for_binding(self, tenant_id: str, binding: UserBinding) -> list[Task]:
        role_set = {normalize_role(role) for role in binding.roles}
        site_ids = set(binding.site_ids)
        tasks = []
        for task in self._task_store.list_all():
            if task.tenant_id != tenant_id:
                continue
            if task.status not in OPEN_STATUSES:
                continue
            if task.site_id and site_ids and task.site_id not in site_ids:
                continue
            if task.assigned_to_provider_user_id == binding.telegram_user_id:
                tasks.append(task)
                continue
            if task.assigned_role:
                if normalize_role(task.assigned_role) in role_set:
                    tasks.append(task)
        return sorted(tasks, key=_task_sort_key)

    def _actor_can_update(self, task: Task, actor_id: str, binding: UserBinding) -> bool:
        if task.assigned_to_provider_user_id == actor_id:
            return True
        if task.assigned_role:
            return normalize_role(task.assigned_role) in {
                normalize_role(role) for role in binding.roles
            }
        return False

    def _update_task_status(self, task: Task, actor_id: str, status: str) -> Task:
        metadata = dict(task.metadata)
        metadata["status_updated_at"] = datetime.now(timezone.utc).isoformat()
        metadata["status_updated_by"] = actor_id
        updates = list(metadata.get("updates") or [])
        updates.append(
            {
                "type": "status",
                "status": status,
                "actor_id": actor_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        metadata["updates"] = updates
        return replace(task, status=status, metadata=metadata)

    def _append_task_update(self, *, task: Task, actor_id: str, update_text: str) -> Task:
        metadata = dict(task.metadata)
        updates = list(metadata.get("updates") or [])
        updates.append(
            {
                "type": "comment",
                "text": update_text,
                "actor_id": actor_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        metadata["updates"] = updates
        return replace(task, metadata=metadata)

    def _append_reassign_request(
        self,
        *,
        task: Task,
        actor_id: str,
        reason: str,
        suggested_role: str | None,
    ) -> Task:
        metadata = dict(task.metadata)
        requests = list(metadata.get("reassign_requests") or [])
        requests.append(
            {
                "actor_id": actor_id,
                "reason": reason,
                "suggested_role": suggested_role,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        metadata["reassign_requests"] = requests
        return replace(task, metadata=metadata)

    def _notify_triage_owner(
        self,
        *,
        tenant_id: str,
        task: Task,
        actor_id: str,
        reason: str,
        suggested_role: str | None,
    ) -> None:
        triage_role = self._resolve_triage_role(tenant_id, task.site_id)
        if not triage_role:
            return
        owner_binding = self._identity_store.find_first_by_role(
            tenant_id=tenant_id,
            role=triage_role,
            site_id=task.site_id,
        )
        if not owner_binding:
            return
        text = "\n".join(
            [
                "Reassign request",
                f"Task ID: {task.task_id}",
                f"Title: {task.title}",
                f"Requested by: {actor_id}",
                f"Reason: {reason}",
                f"Suggested role: {suggested_role or 'none'}",
            ]
        )
        self._telegram.send_message(chat_id=owner_binding.telegram_user_id, text=text)

    def _send_task_completion_confirmation(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        task: Task,
    ) -> None:
        settings = self._resolve_history_settings(tenant_id, task.site_id)
        now = datetime.now(timezone.utc)
        if settings.undo_window_minutes > 0:
            session = TaskUndoSession(
                tenant_id=tenant_id,
                actor_id=actor_id,
                task_id=task.task_id,
                created_at=now,
                expires_at=now + timedelta(minutes=settings.undo_window_minutes),
            )
            self._undo_sessions.start(session)
        link_line = None
        if settings.include_web_history_links:
            link = build_task_history_link(
                task_id=task.task_id,
                tenant_id=tenant_id,
                site_id=task.site_id,
            )
            link_line = f"View history (web): {link}"
        lines = [f"✅ Marked complete: {task.title}"]
        if link_line:
            lines.append(link_line)
        buttons: list[list[TelegramInlineButton]] = []
        action_row: list[TelegramInlineButton] = []
        if settings.undo_window_minutes > 0:
            action_row.append(
                TelegramInlineButton(
                    text="Undo",
                    callback_data=f"{TASK_UNDO_ACTION}:{task.task_id}",
                )
            )
        if settings.include_web_history_links:
            action_row.append(
                TelegramInlineButton(
                    text="View history (web)",
                    callback_data=f"{TASK_HISTORY_ACTION}:{task.task_id}",
                )
            )
        if action_row:
            buttons.append(action_row)
        self._telegram.send_message(
            chat_id=actor_id,
            text="\n".join(lines),
            reply_markup=buttons or None,
        )

    def _resolve_triage_role(self, tenant_id: str, site_id: str | None) -> str | None:
        policy: Mapping[str, Any] = {}
        if self._policy_provider:
            try:
                policy = self._policy_provider(tenant_id, site_id) or {}
            except Exception:
                policy = {}
        routing = policy.get("routing") if isinstance(policy, Mapping) else None
        routing = routing if isinstance(routing, Mapping) else {}
        role = routing.get("triage_owner_role")
        if role:
            return str(role)
        return None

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


def task_list_settings_from_policy(policy: Mapping[str, Any]) -> TaskListSettings:
    capture = policy.get("capture") if isinstance(policy, Mapping) else None
    capture = capture if isinstance(capture, Mapping) else {}
    telegram = capture.get("telegram") if isinstance(capture, Mapping) else None
    telegram = telegram if isinstance(telegram, Mapping) else {}
    task_list = telegram.get("task_list") if isinstance(telegram, Mapping) else None
    task_list = task_list if isinstance(task_list, Mapping) else {}
    page_size = _safe_int(task_list.get("page_size"), DEFAULT_TASK_LIST_PAGE_SIZE)
    max_pages = _safe_int(task_list.get("max_pages"), DEFAULT_TASK_LIST_MAX_PAGES)
    page_size = max(1, min(page_size, 20))
    max_pages = max(1, min(max_pages, 100))
    return TaskListSettings(page_size=page_size, max_pages=max_pages)


def render_task_list(
    tasks: list[Task],
    page: int,
    settings: TaskListSettings,
) -> tuple[str, list[list[TelegramInlineButton]] | None, dict[str, Any]]:
    builder = shared_builder()
    total_tasks = len(tasks)
    pages = builder.paginate(tasks, settings.page_size)
    total_pages = max(1, len(pages)) if total_tasks else 1
    total_pages = min(total_pages, settings.max_pages)
    page = max(1, min(page, total_pages))
    start = (page - 1) * settings.page_size
    page_tasks = pages[page - 1] if pages else []

    lines = [f"My Tasks (page {page}/{total_pages})"]
    if not page_tasks:
        lines.append("No open tasks assigned.")
    else:
        for idx, task in enumerate(page_tasks, start=start + 1):
            status = task.status
            due = task.due_date or "TBD"
            lines.append(f"{idx}. [{task.severity}] {task.title} (due {due}, status {status})")
    if total_tasks > settings.page_size * settings.max_pages:
        lines.append("More tasks available. Refine filters in the dashboard.")
        view_more = builder.view_more_line()
        if view_more:
            lines.append(view_more)

    buttons: list[list[TelegramInlineButton]] = []
    for task in page_tasks:
        buttons.extend(build_task_update_buttons(task.task_id))
    pagination = build_pagination_buttons(page, total_pages)
    if pagination:
        buttons.append(pagination)
    reply_markup = buttons or None
    page_info = {
        "page": page,
        "total_pages": total_pages,
        "total_tasks": total_tasks,
    }
    text = builder.prepare("\n".join(lines))
    return text, reply_markup, page_info


def build_task_update_buttons(task_id: str) -> list[list[TelegramInlineButton]]:
    return [
        [
            TelegramInlineButton(
                text="Complete",
                callback_data=f"{TASK_UPDATE_ACTION}:{task_id}:{TASK_COMPLETE}",
            ),
            TelegramInlineButton(
                text="Blocked",
                callback_data=f"{TASK_UPDATE_ACTION}:{task_id}:{TASK_BLOCKED}",
            ),
        ],
        [
            TelegramInlineButton(
                text="Add update",
                callback_data=f"{TASK_UPDATE_ACTION}:{task_id}:{TASK_ADD_UPDATE}",
            ),
            TelegramInlineButton(
                text="Request reassign",
                callback_data=f"{TASK_REASSIGN_ACTION}:{task_id}",
            ),
        ],
    ]


def build_pagination_buttons(page: int, total_pages: int) -> list[TelegramInlineButton]:
    buttons: list[TelegramInlineButton] = []
    if total_pages <= 1:
        return buttons
    if page > 1:
        buttons.append(
            TelegramInlineButton(
                text="Prev",
                callback_data=f"{LIST_PAGE_ACTION}:{TASK_LIST_KIND}:{page - 1}",
            )
        )
    if page < total_pages:
        buttons.append(
            TelegramInlineButton(
                text="Next",
                callback_data=f"{LIST_PAGE_ACTION}:{TASK_LIST_KIND}:{page + 1}",
            )
        )
    return buttons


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
    attachment_count = len(_extract_attachment_gcs_uris(task))
    if attachment_count:
        label = "attachment" if attachment_count == 1 else "attachments"
        lines.append(f"📎 {attachment_count} {label}")
    evidence_links = _extract_evidence_links(task)
    if evidence_links:
        lines.append("Evidence:")
        lines.extend(f"- {link}" for link in evidence_links)
    evidence_excerpt = task.metadata.get("evidence_excerpt")
    if isinstance(evidence_excerpt, str) and evidence_excerpt:
        lines.append(f"Evidence excerpt: {evidence_excerpt}")
    if task.assigned_role:
        lines.append(f"Assignee role: {task.assigned_role}")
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


def _extract_attachment_gcs_uris(task: Task) -> list[str]:
    raw = task.metadata.get("attachment_gcs_uris")
    if isinstance(raw, list):
        cleaned = [str(item).strip() for item in raw if item]
        return [uri for uri in cleaned if uri]
    bundle = task.metadata.get("evidence_bundle")
    if isinstance(bundle, dict):
        links = bundle.get("evidence_links")
        if isinstance(links, list):
            cleaned: list[str] = []
            for item in links:
                if not isinstance(item, dict):
                    continue
                if item.get("type") != "gcs_uri":
                    continue
                uri = item.get("uri")
                if isinstance(uri, str) and uri.strip():
                    cleaned.append(uri.strip())
            return cleaned
    return []


def _task_list_command(text: str) -> str | None:
    cleaned = text.strip().split()
    if not cleaned:
        return None
    command = cleaned[0].split("@", 1)[0].lower()
    if command in {"/mytasks", "/todo"}:
        return command
    return None


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _task_sort_key(task: Task) -> tuple:
    due = task.due_date or "9999-12-31"
    severity_rank = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}.get(task.severity, 4)
    return (due, severity_rank, task.created_at)


def _default_site(binding: UserBinding) -> str | None:
    if len(binding.site_ids) == 1:
        return binding.site_ids[0]
    return None


def _parse_reassign_text(text: str) -> tuple[str, str | None]:
    reason_lines: list[str] = []
    suggested_role = None
    for line in text.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            key_clean = key.strip().lower()
            if key_clean in {"role", "suggested role", "suggested_role"}:
                suggested_role = value.strip() or None
                continue
        reason_lines.append(line)
    reason = "\n".join(line.strip() for line in reason_lines).strip()
    return reason, suggested_role
