from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping
from uuid import uuid4

from hospo_os.action_hub.alerts import (
    ALERT_STATUS_ASSIGNED,
    ALERT_STATUS_DISMISSED,
    ALERT_STATUS_NEW,
    ALERT_STATUS_READ,
    ALERT_STATUS_SNOOZED,
    ALERT_STATUS_TASK_CREATED,
    Alert,
    AlertStore,
)
from hospo_os.action_hub.history_links import build_alert_history_link, history_settings_from_policy
from hospo_os.action_hub.tasks import Task, TaskMeta, TaskMetaStore, TaskStore
from hospo_os.action_hub.telegram_inbox_constants import (
    INBOX_FILTER_ALL,
    INBOX_TAB_REVIEW,
    build_inbox_open_callback,
)
from hospo_os.action_hub.telegram_tasks import (
    TASKS_OPEN_ACTION,
    build_task_card,
    build_task_update_buttons,
)
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.telegram.client import TelegramApiError, TelegramClient, TelegramInlineButton
from hospo_os.telegram.message_builder import shared_builder

ALERTS_OPEN_ACTION = "alerts_open"
ALERTS_PAGE_ACTION = "alerts_page"
ALERT_OPEN_ACTION = "alert_open"
ALERT_BACK_ACTION = "alert_back"
ALERT_CREATE_TASK_ACTION = "alert_create_task"
HOME_CREATE_TASK_ACTION = "home_create_task"
HOME_HELP_ACTION = "home_help"
ALERT_SNOOZE_ACTION = "alert_snooze"
ALERT_DISMISS_ACTION = "alert_dismiss"
ALERT_ASSIGN_ACTION = "alert_assign"
ALERT_UNDO_ACTION = "alert_undo"
ALERT_HISTORY_ACTION = "alert_history"

DEFAULT_ALERT_LIST_PAGE_SIZE = 3
DEFAULT_ALERT_LIST_MAX_PAGES = 20
DEFAULT_SNOOZE_HOURS = 4

AlertPolicyProvider = Callable[[str, str | None], Mapping[str, Any]]


@dataclass(frozen=True)
class AlertListSettings:
    page_size: int
    max_pages: int


@dataclass(frozen=True)
class AlertsInboxSettings:
    enabled: bool
    badge_counts_include_read_unhandled: bool
    assign_enabled: bool
    allow_dismiss_by_severity: Mapping[str, bool]
    require_open_before_create_task: bool
    default_snooze_hours: int
    p1_unread_reminder_after_hours: int
    p1_unread_reminder_repeat_max: int
    p1_unread_escalate_after_hours: int
    p1_unread_escalate_to_role: str
    include_web_history_links: bool
    undo_window_minutes: int


@dataclass(frozen=True)
class AlertAssignSession:
    tenant_id: str
    actor_id: str
    alert_id: str
    started_at: datetime


class AlertAssignSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], AlertAssignSession] = {}

    def start(self, session: AlertAssignSession) -> AlertAssignSession:
        key = (session.tenant_id, session.actor_id)
        self._sessions[key] = session
        return session

    def consume(self, tenant_id: str, actor_id: str) -> AlertAssignSession | None:
        return self._sessions.pop((tenant_id, actor_id), None)

    def peek(self, tenant_id: str, actor_id: str) -> AlertAssignSession | None:
        return self._sessions.get((tenant_id, actor_id))


@dataclass(frozen=True)
class AlertUndoSession:
    tenant_id: str
    actor_id: str
    alert_id: str
    created_at: datetime
    expires_at: datetime


class AlertUndoSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str, str], AlertUndoSession] = {}

    def start(self, session: AlertUndoSession) -> AlertUndoSession:
        self._sessions[(session.tenant_id, session.actor_id, session.alert_id)] = session
        return session

    def consume(self, tenant_id: str, actor_id: str, alert_id: str) -> AlertUndoSession | None:
        return self._sessions.pop((tenant_id, actor_id, alert_id), None)

    def peek(self, tenant_id: str, actor_id: str, alert_id: str) -> AlertUndoSession | None:
        return self._sessions.get((tenant_id, actor_id, alert_id))


@dataclass(frozen=True)
class HomePanelState:
    tenant_id: str
    actor_id: str
    chat_id: str
    message_id: str
    updated_at: datetime


@dataclass(frozen=True)
class CreateTaskSession:
    tenant_id: str
    actor_id: str
    site_id: str | None
    started_at: datetime


class CreateTaskSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], CreateTaskSession] = {}

    def start(self, session: CreateTaskSession) -> CreateTaskSession:
        self._sessions[(session.tenant_id, session.actor_id)] = session
        return session

    def peek(self, tenant_id: str, actor_id: str) -> CreateTaskSession | None:
        return self._sessions.get((tenant_id, actor_id))

    def consume(self, tenant_id: str, actor_id: str) -> CreateTaskSession | None:
        return self._sessions.pop((tenant_id, actor_id), None)


class HomePanelStore:
    def __init__(self) -> None:
        self._states: dict[tuple[str, str], HomePanelState] = {}

    def get(self, tenant_id: str, actor_id: str) -> HomePanelState | None:
        return self._states.get((tenant_id, actor_id))

    def upsert(self, state: HomePanelState) -> HomePanelState:
        self._states[(state.tenant_id, state.actor_id)] = state
        return state


class TelegramHomePanelService:
    def __init__(
        self,
        *,
        alert_store: AlertStore,
        telegram_client: TelegramClient,
        identity_store: IdentityStore,
        audit_log: AuditLogStore,
        policy_provider: AlertPolicyProvider | None,
        state_store: HomePanelStore,
        create_task_sessions: CreateTaskSessionStore | None = None,
    ) -> None:
        self._alert_store = alert_store
        self._telegram = telegram_client
        self._identity_store = identity_store
        self._audit_log = audit_log
        self._policy_provider = policy_provider
        self._state_store = state_store
        self._create_task_sessions = create_task_sessions

    def send_home_panel(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        chat_id: str,
        site_id: str | None,
    ) -> dict[str, Any] | None:
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Please complete onboarding before using Action Hub.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=actor_id,
                action="home_panel",
                status="denied",
                message="User not onboarded",
                payload={"reason": "unbound_user"},
            )
            return {"status": "denied"}

        resolved_site_id = site_id or _default_site(binding)
        settings = alerts_inbox_settings_from_policy(
            _safe_policy(self._policy_provider, tenant_id, resolved_site_id)
        )
        alerts = _list_alerts_for_binding(self._alert_store.list_all(), tenant_id, binding)
        badge = 0 if not settings.enabled else _badge_count(alerts, actor_id, settings)
        text = build_home_panel_text(badge)
        buttons = build_home_panel_buttons(badge, can_create_task=_can_create_task(binding))
        existing = self._state_store.get(tenant_id, actor_id)
        now = datetime.now(timezone.utc)
        if existing:
            try:
                self._telegram.edit_message(
                    chat_id=existing.chat_id,
                    message_id=existing.message_id,
                    text=text,
                    reply_markup=buttons,
                )
                self._state_store.upsert(
                    HomePanelState(
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        chat_id=existing.chat_id,
                        message_id=existing.message_id,
                        updated_at=now,
                    )
                )
                self._pin_home_panel(existing.chat_id, existing.message_id)
            except TelegramApiError:
                # If the previous home panel message can't be edited (deleted/invalid),
                # fall back to sending a new panel.
                message = self._telegram.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_markup=buttons,
                )
                self._state_store.upsert(
                    HomePanelState(
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        chat_id=chat_id,
                        message_id=message.message_id,
                        updated_at=now,
                    )
                )
                self._pin_home_panel(chat_id, message.message_id)
        else:
            message = self._telegram.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=buttons,
            )
            self._state_store.upsert(
                HomePanelState(
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    chat_id=chat_id,
                    message_id=message.message_id,
                    updated_at=now,
                )
            )
            self._pin_home_panel(chat_id, message.message_id)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="home_panel",
            status="success",
            message=None,
            payload={"badge_count": badge},
        )
        return {"status": "sent", "badge_count": badge}

    def handle_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        callback_data: str,
        site_id: str | None = None,
    ) -> dict[str, Any] | None:
        if not actor_id:
            return None
        action = callback_data.split(":", 1)[0]
        if action not in {HOME_CREATE_TASK_ACTION, HOME_HELP_ACTION}:
            return None
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Please complete onboarding before using Action Hub.",
            )
            return {"status": "denied", "reason": "unbound_user"}
        resolved_site_id = site_id or _default_site(binding)
        if action == HOME_HELP_ACTION:
            self._send_help(actor_id)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                actor_id=actor_id,
                action="home_panel_help",
                status="success",
                message=None,
                payload={},
            )
            return {"status": "help_sent"}
        if not _can_create_task(binding):
            self._telegram.send_message(
                chat_id=actor_id,
                text="Only managers can create tasks.",
            )
            return {"status": "denied", "reason": "role"}
        if self._create_task_sessions is None:
            return {"status": "ignored", "reason": "no_session_store"}
        self._create_task_sessions.start(
            CreateTaskSession(
                tenant_id=tenant_id,
                actor_id=actor_id,
                site_id=resolved_site_id,
                started_at=datetime.now(timezone.utc),
            )
        )
        self._telegram.send_message(
            chat_id=actor_id,
            text="Send the task details in one message. I'll create a draft for confirmation.",
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="home_panel_create_task",
            status="prompted",
            message=None,
            payload={},
        )
        return {"status": "prompted"}

    def _send_help(self, actor_id: str) -> None:
        lines = [
            "Action Hub Help",
            "- Use the Home Panel buttons to open To-Do or Inbox.",
            "- Inbox has Review and Alerts tabs.",
            "- To create a task, tap Create Task and reply with the details.",
            "- Use /inbox or /mytasks if you prefer commands.",
        ]
        self._telegram.send_message(chat_id=actor_id, text="\n".join(lines))

    def _pin_home_panel(self, chat_id: str, message_id: str) -> None:
        try:
            self._telegram.pin_message(chat_id=chat_id, message_id=message_id)
        except Exception:
            return

    def _resolve_binding(self, tenant_id: str, actor_id: str) -> UserBinding | None:
        try:
            return self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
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


class TelegramAlertsService:
    def __init__(
        self,
        *,
        alert_store: AlertStore,
        task_store: TaskStore | None,
        task_meta_store: TaskMetaStore | None,
        telegram_client: TelegramClient,
        audit_log: AuditLogStore,
        identity_store: IdentityStore,
        policy_provider: AlertPolicyProvider | None,
        assign_sessions: AlertAssignSessionStore,
        undo_sessions: AlertUndoSessionStore | None = None,
    ) -> None:
        self._alert_store = alert_store
        self._task_store = task_store
        self._task_meta_store = task_meta_store
        self._telegram = telegram_client
        self._audit_log = audit_log
        self._identity_store = identity_store
        self._policy_provider = policy_provider
        self._assign_sessions = assign_sessions
        self._undo_sessions = undo_sessions or AlertUndoSessionStore()

    def handle_update_response(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        text: str,
    ) -> dict[str, Any] | None:
        session = self._assign_sessions.peek(tenant_id, actor_id)
        if not session:
            return None
        cleaned = text.strip()
        if not cleaned:
            self._telegram.send_message(
                chat_id=actor_id, text="Please provide a Telegram user ID to assign."
            )
            return {"status": "invalid", "reason": "empty_assignee"}
        target_id = _extract_assignee_id(cleaned)
        if not target_id:
            self._telegram.send_message(
                chat_id=actor_id, text="Please provide a Telegram user ID to assign."
            )
            return {"status": "invalid", "reason": "invalid_assignee"}

        alert = self._alert_store.get(tenant_id, session.alert_id)
        if not alert:
            self._assign_sessions.consume(tenant_id, actor_id)
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": session.alert_id}
        if not self._actor_can_access(alert, actor_id):
            self._assign_sessions.consume(tenant_id, actor_id)
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=alert.site_id,
                actor_id=actor_id,
                action="alert_assign",
                status="denied",
                message="Actor not assigned",
                payload={"alert_id": alert.alert_id},
            )
            return {"status": "denied", "alert_id": alert.alert_id}

        try:
            self._identity_store.require_binding(tenant_id, target_id)
        except UnboundUserError:
            self._telegram.send_message(chat_id=actor_id, text="That user is not onboarded.")
            return {"status": "invalid", "reason": "assignee_not_onboarded"}

        self._assign_sessions.consume(tenant_id, actor_id)
        now = datetime.now(timezone.utc)
        updated = replace(
            alert,
            status=ALERT_STATUS_ASSIGNED,
            assigned_to_user_id=target_id,
            handled_at=now,
            last_viewed_at=None,
            metadata={
                **alert.metadata,
                "assigned_from_user_id": actor_id,
                "assigned_at": now.isoformat(),
            },
        )
        self._alert_store.update(updated)
        self._telegram.send_message(chat_id=actor_id, text=f"Alert assigned to {target_id}.")
        self._telegram.send_message(
            chat_id=target_id, text="A new alert was assigned to you. Open Inbox."
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_assigned",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id, "assigned_to": target_id},
        )
        return {"status": "assigned", "alert_id": alert.alert_id, "assigned_to": target_id}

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
        if action == ALERTS_OPEN_ACTION:
            return self._handle_alerts_open(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
            )
        if action == ALERTS_PAGE_ACTION and len(parts) == 2:
            page = _safe_int(parts[1], default=1)
            return self._handle_alerts_page(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                page=page,
            )
        if action == ALERT_OPEN_ACTION and len(parts) == 3:
            return self._handle_alert_open(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                alert_id=parts[1],
                page=_safe_int(parts[2], default=1),
            )
        if action == ALERT_BACK_ACTION and len(parts) == 3:
            return self._handle_alert_back(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                alert_id=parts[1],
                page=_safe_int(parts[2], default=1),
            )
        if action == ALERT_CREATE_TASK_ACTION and len(parts) == 2:
            return self._handle_alert_create_task(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                alert_id=parts[1],
            )
        if action == ALERT_SNOOZE_ACTION and len(parts) == 2:
            return self._handle_alert_snooze(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                alert_id=parts[1],
            )
        if action == ALERT_DISMISS_ACTION and len(parts) == 2:
            return self._handle_alert_dismiss(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                alert_id=parts[1],
            )
        if action == ALERT_UNDO_ACTION and len(parts) == 2:
            return self._handle_alert_undo(
                tenant_id=tenant_id,
                actor_id=actor_id,
                alert_id=parts[1],
            )
        if action == ALERT_HISTORY_ACTION and len(parts) == 2:
            return self._handle_alert_history(
                tenant_id=tenant_id,
                actor_id=actor_id,
                alert_id=parts[1],
            )
        if action == ALERT_ASSIGN_ACTION and len(parts) == 2:
            return self._handle_alert_assign(
                tenant_id=tenant_id,
                actor_id=actor_id,
                alert_id=parts[1],
            )
        return None

    def _handle_alerts_open(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id:
            return {"status": "ignored"}
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Please complete onboarding before using Inbox.",
            )
            return {"status": "denied"}

        resolved_site_id = _default_site(binding)
        settings = self._resolve_alert_list_settings(tenant_id, resolved_site_id)
        inbox_settings = self._resolve_alerts_inbox_settings(tenant_id, resolved_site_id)
        if not inbox_settings.enabled:
            self._telegram.send_message(chat_id=actor_id, text="Alerts inbox is disabled.")
            return {"status": "denied"}
        alerts = _list_alerts_for_binding(self._alert_store.list_all(), tenant_id, binding)
        page = 1
        text, buttons, page_info = render_alert_list(alerts, page, settings, actor_id)
        message = self._telegram.send_message(chat_id=chat_id, text=text, reply_markup=buttons)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="alerts_list",
            status="success",
            message=None,
            payload={
                "page": page,
                "page_size": settings.page_size,
                "total_alerts": len(alerts),
                "total_pages": page_info["total_pages"],
                "message_id": message.message_id,
            },
        )
        return {"status": "sent", **page_info}

    def _handle_alerts_page(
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
                text="Please complete onboarding before using Inbox.",
            )
            return {"status": "denied"}

        resolved_site_id = _default_site(binding)
        settings = self._resolve_alert_list_settings(tenant_id, resolved_site_id)
        inbox_settings = self._resolve_alerts_inbox_settings(tenant_id, resolved_site_id)
        if not inbox_settings.enabled:
            self._telegram.send_message(chat_id=actor_id, text="Alerts inbox is disabled.")
            return {"status": "denied"}
        alerts = _list_alerts_for_binding(self._alert_store.list_all(), tenant_id, binding)
        text, buttons, page_info = render_alert_list(alerts, page, settings, actor_id)
        self._telegram.edit_message(
            chat_id=chat_id, message_id=message_id, text=text, reply_markup=buttons
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="alerts_list_page",
            status="success",
            message=None,
            payload={"page": page_info["page"], "total_pages": page_info["total_pages"]},
        )
        return {"status": "updated", **page_info}

    def _handle_alert_open(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        alert_id: str,
        page: int,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id or not message_id:
            return {"status": "ignored"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or not self._actor_can_access(alert, actor_id):
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        now = datetime.now(timezone.utc)
        if alert.last_viewed_at is None:
            alert = replace(alert, last_viewed_at=now)
            self._alert_store.update(alert)

        settings = self._resolve_alerts_inbox_settings(tenant_id, alert.site_id)
        text, buttons = render_alert_detail(alert, settings, page)
        self._telegram.edit_message(
            chat_id=chat_id, message_id=message_id, text=text, reply_markup=buttons
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_open",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id, "page": page},
        )
        return {"status": "opened", "alert_id": alert.alert_id}

    def _handle_alert_back(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        alert_id: str,
        page: int,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id or not message_id:
            return {"status": "ignored"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or not self._actor_can_access(alert, actor_id):
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        now = datetime.now(timezone.utc)
        if alert.status in {ALERT_STATUS_NEW, ALERT_STATUS_ASSIGNED}:
            alert = replace(alert, status=ALERT_STATUS_READ, last_viewed_at=now)
            self._alert_store.update(alert)

        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            return {"status": "denied"}
        resolved_site_id = _default_site(binding)
        settings = self._resolve_alert_list_settings(tenant_id, resolved_site_id)
        alerts = _list_alerts_for_binding(self._alert_store.list_all(), tenant_id, binding)
        text, buttons, page_info = render_alert_list(alerts, page, settings, actor_id)
        self._telegram.edit_message(
            chat_id=chat_id, message_id=message_id, text=text, reply_markup=buttons
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_back",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id, "page": page},
        )
        return {"status": "back", **page_info}

    def _handle_alert_create_task(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        alert_id: str,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id or not message_id:
            return {"status": "ignored"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or not self._actor_can_access(alert, actor_id):
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        if alert.status in {ALERT_STATUS_DISMISSED, ALERT_STATUS_TASK_CREATED}:
            self._telegram.send_message(chat_id=actor_id, text="Alert already handled.")
            return {"status": "noop", "alert_id": alert.alert_id}

        settings = self._resolve_alerts_inbox_settings(tenant_id, alert.site_id)
        if settings.require_open_before_create_task and alert.last_viewed_at is None:
            self._telegram.send_message(
                chat_id=actor_id, text="Please open the alert before creating a task."
            )
            return {"status": "denied", "reason": "not_opened"}

        if not self._task_store or not self._task_meta_store:
            self._telegram.send_message(chat_id=actor_id, text="Task creation unavailable.")
            return {"status": "unavailable"}

        task = build_task_from_alert(alert, actor_id=actor_id)
        if task.assigned_to_provider_user_id:
            target_binding = self._identity_store.lookup_binding(
                tenant_id, task.assigned_to_provider_user_id
            )
            if not target_binding or not target_binding.active:
                task = replace(task, assigned_to_provider_user_id=actor_id)
        self._task_store.create(task)
        meta = build_task_meta_from_alert(alert, task_id=task.task_id)
        self._task_meta_store.upsert(meta)

        now = datetime.now(timezone.utc)
        updated_alert = replace(
            alert,
            status=ALERT_STATUS_TASK_CREATED,
            handled_at=now,
            linked_task_id=task.task_id,
        )
        self._alert_store.update(updated_alert)

        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=f"Task created from alert {alert.alert_id} (task {task.task_id}).",
            reply_markup=None,
        )
        assignee_chat_id = task.assigned_to_provider_user_id or actor_id
        if assignee_chat_id:
            self._telegram.send_message(
                chat_id=assignee_chat_id,
                text=build_task_card(task),
                reply_markup=build_task_update_buttons(task.task_id),
            )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_create_task",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id, "task_id": task.task_id},
        )
        return {"status": "created", "task_id": task.task_id}

    def _handle_alert_snooze(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        alert_id: str,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id or not message_id:
            return {"status": "ignored"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or not self._actor_can_access(alert, actor_id):
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        settings = self._resolve_alerts_inbox_settings(tenant_id, alert.site_id)
        now = datetime.now(timezone.utc)
        snoozed_until = now + timedelta(hours=settings.default_snooze_hours)
        updated = replace(
            alert,
            status=ALERT_STATUS_SNOOZED,
            snoozed_until=snoozed_until,
            handled_at=now,
        )
        self._alert_store.update(updated)
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=f"Alert snoozed until {snoozed_until.isoformat()}",
            reply_markup=None,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_snoozed",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id, "snoozed_until": snoozed_until.isoformat()},
        )
        return {"status": "snoozed", "alert_id": alert.alert_id}

    def _handle_alert_dismiss(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        alert_id: str,
    ) -> dict[str, Any]:
        if not actor_id or not chat_id or not message_id:
            return {"status": "ignored"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or not self._actor_can_access(alert, actor_id):
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        settings = self._resolve_alerts_inbox_settings(tenant_id, alert.site_id)
        if not _dismiss_allowed(alert.severity, settings.allow_dismiss_by_severity):
            self._telegram.send_message(chat_id=actor_id, text="Dismiss not allowed.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=alert.site_id,
                actor_id=actor_id,
                action="alert_dismiss",
                status="denied",
                message="Dismiss not allowed for severity",
                payload={"alert_id": alert.alert_id, "severity": alert.severity},
            )
            return {"status": "denied", "alert_id": alert.alert_id}

        now = datetime.now(timezone.utc)
        updated = replace(
            alert,
            status=ALERT_STATUS_DISMISSED,
            handled_at=now,
            metadata={**alert.metadata, "dismissed_reason": "dismissed"},
        )
        self._alert_store.update(updated)
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=f"Alert dismissed ({alert.alert_id}).",
            reply_markup=None,
        )
        self._send_alert_dismiss_confirmation(
            tenant_id=tenant_id,
            actor_id=actor_id,
            alert=updated,
            settings=settings,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_dismissed",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id},
        )
        return {"status": "dismissed", "alert_id": alert.alert_id}

    def _handle_alert_undo(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        alert_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        session = self._undo_sessions.consume(tenant_id, actor_id, alert_id)
        if not session:
            self._telegram.send_message(chat_id=actor_id, text="Undo is no longer available.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="alert_undo",
                status="expired",
                message="Undo session missing",
                payload={"alert_id": alert_id},
            )
            return {"status": "expired", "alert_id": alert_id}
        now = datetime.now(timezone.utc)
        if now > session.expires_at:
            self._telegram.send_message(chat_id=actor_id, text="Undo window has expired.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="alert_undo",
                status="expired",
                message="Undo window expired",
                payload={"alert_id": alert_id},
            )
            return {"status": "expired", "alert_id": alert_id}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert:
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="alert_undo",
                status="not_found",
                message="Alert missing",
                payload={"alert_id": alert_id},
            )
            return {"status": "not_found", "alert_id": alert_id}
        if alert.status != ALERT_STATUS_DISMISSED:
            self._telegram.send_message(chat_id=actor_id, text="Alert is not dismissed.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=alert.site_id,
                actor_id=actor_id,
                action="alert_undo",
                status="invalid",
                message="Alert not dismissed",
                payload={"alert_id": alert_id, "status": alert.status},
            )
            return {"status": "invalid", "alert_id": alert_id}
        restored_status = ALERT_STATUS_READ if alert.last_viewed_at else ALERT_STATUS_NEW
        metadata = dict(alert.metadata)
        metadata.pop("dismissed_reason", None)
        updated = replace(
            alert,
            status=restored_status,
            handled_at=None,
            snoozed_until=None,
            metadata=metadata,
        )
        self._alert_store.update(updated)
        self._telegram.send_message(chat_id=actor_id, text="Undo applied. Alert restored.")
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_undo",
            status="success",
            message=None,
            payload={"alert_id": alert_id, "restored_status": restored_status},
        )
        return {"status": "restored", "alert_id": alert_id}

    def _handle_alert_history(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        alert_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert:
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}
        link = build_alert_history_link(
            alert_id=alert.alert_id,
            tenant_id=tenant_id,
            site_id=alert.site_id,
        )
        self._telegram.send_message(chat_id=actor_id, text=f"View history (web): {link}")
        return {"status": "sent", "alert_id": alert_id}

    def _handle_alert_assign(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        alert_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or not self._actor_can_access(alert, actor_id):
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        settings = self._resolve_alerts_inbox_settings(tenant_id, alert.site_id)
        if not settings.assign_enabled:
            self._telegram.send_message(chat_id=actor_id, text="Assign not available.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=alert.site_id,
                actor_id=actor_id,
                action="alert_assign",
                status="denied",
                message="Assign disabled",
                payload={"alert_id": alert.alert_id},
            )
            return {"status": "denied", "alert_id": alert.alert_id}

        session = AlertAssignSession(
            tenant_id=tenant_id,
            actor_id=actor_id,
            alert_id=alert.alert_id,
            started_at=datetime.now(timezone.utc),
        )
        self._assign_sessions.start(session)
        self._telegram.send_message(
            chat_id=actor_id, text="Reply with the Telegram user ID to assign."
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="alert_assign_prompt",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id},
        )
        return {"status": "prompted", "alert_id": alert.alert_id}

    def _send_alert_dismiss_confirmation(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        alert: Alert,
        settings: AlertsInboxSettings,
    ) -> None:
        now = datetime.now(timezone.utc)
        if settings.undo_window_minutes > 0:
            session = AlertUndoSession(
                tenant_id=tenant_id,
                actor_id=actor_id,
                alert_id=alert.alert_id,
                created_at=now,
                expires_at=now + timedelta(minutes=settings.undo_window_minutes),
            )
            self._undo_sessions.start(session)
        link_line = None
        if settings.include_web_history_links:
            link = build_alert_history_link(
                alert_id=alert.alert_id,
                tenant_id=tenant_id,
                site_id=alert.site_id,
            )
            link_line = f"View history (web): {link}"
        lines = [f"✅ Alert dismissed: {alert.title}"]
        if link_line:
            lines.append(link_line)
        buttons: list[list[TelegramInlineButton]] = []
        action_row: list[TelegramInlineButton] = []
        if settings.undo_window_minutes > 0:
            action_row.append(
                TelegramInlineButton(
                    text="Undo",
                    callback_data=f"{ALERT_UNDO_ACTION}:{alert.alert_id}",
                )
            )
        if settings.include_web_history_links:
            action_row.append(
                TelegramInlineButton(
                    text="View history (web)",
                    callback_data=f"{ALERT_HISTORY_ACTION}:{alert.alert_id}",
                )
            )
        if action_row:
            buttons.append(action_row)
        self._telegram.send_message(
            chat_id=actor_id,
            text="\n".join(lines),
            reply_markup=buttons or None,
        )

    def _resolve_binding(self, tenant_id: str, actor_id: str) -> UserBinding | None:
        try:
            return self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            return None

    def _resolve_alert_list_settings(
        self, tenant_id: str, site_id: str | None
    ) -> AlertListSettings:
        policy = _safe_policy(self._policy_provider, tenant_id, site_id)
        return alert_list_settings_from_policy(policy)

    def _resolve_alerts_inbox_settings(
        self, tenant_id: str, site_id: str | None
    ) -> AlertsInboxSettings:
        policy = _safe_policy(self._policy_provider, tenant_id, site_id)
        return alerts_inbox_settings_from_policy(policy)

    def _actor_can_access(self, alert: Alert, actor_id: str) -> bool:
        return alert.assigned_to_user_id == actor_id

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


def build_home_panel_text(alert_badge_count: int) -> str:
    return "\n".join(
        [
            "Action Hub Home",
            f"Inbox alerts: {alert_badge_count}",
            "Use the buttons below to navigate.",
        ]
    )


def build_home_panel_buttons(
    alert_badge_count: int, *, can_create_task: bool
) -> list[list[TelegramInlineButton]]:
    label = f"Inbox ({alert_badge_count})"
    rows: list[list[TelegramInlineButton]] = [
        [
            TelegramInlineButton(text="To-Do", callback_data=TASKS_OPEN_ACTION),
            TelegramInlineButton(
                text=label,
                callback_data=build_inbox_open_callback(INBOX_TAB_REVIEW, INBOX_FILTER_ALL),
            ),
        ],
    ]
    extras: list[TelegramInlineButton] = []
    if can_create_task:
        extras.append(
            TelegramInlineButton(text="Create Task", callback_data=HOME_CREATE_TASK_ACTION)
        )
    extras.append(TelegramInlineButton(text="Help", callback_data=HOME_HELP_ACTION))
    if extras:
        rows.append(extras)
    return rows


def _can_create_task(binding: UserBinding) -> bool:
    roles = {role.strip().lower() for role in binding.roles or []}
    if not roles:
        return True
    return bool(roles & {"owner", "gm", "ops_director", "finance", "manager"})


def alert_list_settings_from_policy(policy: Mapping[str, Any]) -> AlertListSettings:
    capture = policy.get("capture") if isinstance(policy, Mapping) else None
    capture = capture if isinstance(capture, Mapping) else {}
    telegram = capture.get("telegram") if isinstance(capture, Mapping) else None
    telegram = telegram if isinstance(telegram, Mapping) else {}
    alerts_list = telegram.get("alerts_list") if isinstance(telegram, Mapping) else None
    alerts_list = alerts_list if isinstance(alerts_list, Mapping) else {}
    page_size = _safe_int(alerts_list.get("page_size"), DEFAULT_ALERT_LIST_PAGE_SIZE)
    max_pages = _safe_int(alerts_list.get("max_pages"), DEFAULT_ALERT_LIST_MAX_PAGES)
    page_size = max(1, min(page_size, 5))
    max_pages = max(1, min(max_pages, 100))
    return AlertListSettings(page_size=page_size, max_pages=max_pages)


def alerts_inbox_settings_from_policy(policy: Mapping[str, Any]) -> AlertsInboxSettings:
    inbox = policy.get("alerts_inbox") if isinstance(policy, Mapping) else None
    inbox = inbox if isinstance(inbox, Mapping) else {}
    allow_dismiss = inbox.get("allow_dismiss_by_severity")
    allow_dismiss = allow_dismiss if isinstance(allow_dismiss, Mapping) else {}
    defaults = {
        "info": True,
        "warning": True,
        "urgent": False,
        "safety": False,
    }
    allow_dismiss_by_severity = {**defaults, **allow_dismiss}
    history_settings = history_settings_from_policy(policy)
    reminder_after = _safe_int(inbox.get("p1_unread_reminder_after_hours"), 2)
    reminder_after = max(0, reminder_after)
    reminder_repeat = _safe_int(inbox.get("p1_unread_reminder_repeat_max"), 1)
    reminder_repeat = max(0, reminder_repeat)
    escalate_after = _safe_int(inbox.get("p1_unread_escalate_after_hours"), 0)
    escalate_after = max(0, escalate_after)
    escalate_to_role = str(inbox.get("p1_unread_escalate_to_role") or "OWNER")
    return AlertsInboxSettings(
        enabled=bool(inbox.get("enabled", True)),
        badge_counts_include_read_unhandled=bool(
            inbox.get("badge_counts_include_read_unhandled", True)
        ),
        assign_enabled=bool(inbox.get("assign_enabled", True)),
        allow_dismiss_by_severity=allow_dismiss_by_severity,
        require_open_before_create_task=bool(inbox.get("require_open_before_create_task", True)),
        default_snooze_hours=_safe_int(inbox.get("default_snooze_hours"), DEFAULT_SNOOZE_HOURS),
        p1_unread_reminder_after_hours=reminder_after,
        p1_unread_reminder_repeat_max=reminder_repeat,
        p1_unread_escalate_after_hours=escalate_after,
        p1_unread_escalate_to_role=escalate_to_role,
        include_web_history_links=history_settings.include_web_history_links,
        undo_window_minutes=history_settings.undo_window_minutes,
    )


def render_alert_list(
    alerts: list[Alert],
    page: int,
    settings: AlertListSettings,
    actor_id: str,
    *,
    open_callback_builder: Callable[[Alert, int], str] | None = None,
    page_callback_builder: Callable[[int], str] | None = None,
) -> tuple[str, list[list[TelegramInlineButton]] | None, dict[str, Any]]:
    builder = shared_builder()
    total_alerts = len(alerts)
    pages = builder.paginate(alerts, settings.page_size)
    total_pages = max(1, len(pages)) if total_alerts else 1
    total_pages = min(total_pages, settings.max_pages)
    page = max(1, min(page, total_pages))
    start = (page - 1) * settings.page_size
    page_alerts = pages[page - 1] if pages else []

    lines = [f"Alerts Inbox (page {page}/{total_pages})"]
    if not page_alerts:
        lines.append("No alerts in your inbox.")
    else:
        for idx, alert in enumerate(page_alerts, start=start + 1):
            status = _display_status(alert, actor_id)
            updated = alert.data_updated_as_of.isoformat()
            lines.append(f"{idx}. [{alert.severity}] {alert.title} ({status}, updated {updated})")
    if total_alerts > settings.page_size * settings.max_pages:
        lines.append("More alerts available. Review in the dashboard.")
        view_more = builder.view_more_line()
        if view_more:
            lines.append(view_more)

    if open_callback_builder is None:

        def open_callback_builder(alert: Alert, current_page: int) -> str:
            return f"{ALERT_OPEN_ACTION}:{alert.alert_id}:{current_page}"

    if page_callback_builder is None:

        def page_callback_builder(target_page: int) -> str:
            return f"{ALERTS_PAGE_ACTION}:{target_page}"

    buttons: list[list[TelegramInlineButton]] = []
    for idx, alert in enumerate(page_alerts, start=start + 1):
        buttons.append(
            [
                TelegramInlineButton(
                    text=f"Open {idx}",
                    callback_data=open_callback_builder(alert, page),
                )
            ]
        )
    pagination = build_alert_pagination_buttons(
        page, total_pages, callback_builder=page_callback_builder
    )
    if pagination:
        buttons.append(pagination)
    reply_markup = buttons or None
    page_info = {"page": page, "total_pages": total_pages, "total_alerts": total_alerts}
    return "\n".join(lines), reply_markup, page_info


def render_alert_detail(
    alert: Alert,
    settings: AlertsInboxSettings,
    page: int,
    *,
    back_callback_builder: Callable[[str, int], str] | None = None,
) -> tuple[str, list[list[TelegramInlineButton]] | None]:
    lines = [
        "Alert Detail",
        f"Title: {alert.title}",
        f"Severity: {alert.severity}",
        f"Data updated: {alert.data_updated_as_of.isoformat()}",
    ]
    if alert.source_agent:
        lines.append(f"Source agent: {alert.source_agent}")
    if alert.preview_lines:
        lines.append("Preview:")
        lines.extend(f"- {line}" for line in alert.preview_lines)
    evidence = _extract_evidence_refs(alert)
    if evidence:
        lines.append("Evidence:")
        lines.extend(f"- {ref}" for ref in evidence)
    lines.append(f"Alert ID: {alert.alert_id}")

    if back_callback_builder is None:

        def back_callback_builder(alert_id: str, current_page: int) -> str:
            return f"{ALERT_BACK_ACTION}:{alert_id}:{current_page}"

    buttons: list[list[TelegramInlineButton]] = []
    action_row: list[TelegramInlineButton] = [
        TelegramInlineButton(
            text="Create task", callback_data=f"{ALERT_CREATE_TASK_ACTION}:{alert.alert_id}"
        ),
        TelegramInlineButton(
            text="Snooze", callback_data=f"{ALERT_SNOOZE_ACTION}:{alert.alert_id}"
        ),
    ]
    if _dismiss_allowed(alert.severity, settings.allow_dismiss_by_severity):
        action_row.append(
            TelegramInlineButton(
                text="Dismiss", callback_data=f"{ALERT_DISMISS_ACTION}:{alert.alert_id}"
            )
        )
    if settings.assign_enabled:
        action_row.append(
            TelegramInlineButton(
                text="Assign", callback_data=f"{ALERT_ASSIGN_ACTION}:{alert.alert_id}"
            )
        )
    buttons.append(action_row)
    buttons.append(
        [
            TelegramInlineButton(
                text="Back", callback_data=back_callback_builder(alert.alert_id, page)
            )
        ]
    )
    return "\n".join(lines), buttons


def build_alert_pagination_buttons(
    page: int,
    total_pages: int,
    *,
    callback_builder: Callable[[int], str] | None = None,
) -> list[TelegramInlineButton]:
    buttons: list[TelegramInlineButton] = []
    if total_pages <= 1:
        return buttons
    if callback_builder is None:

        def callback_builder(target_page: int) -> str:
            return f"{ALERTS_PAGE_ACTION}:{target_page}"

    if page > 1:
        buttons.append(TelegramInlineButton(text="Prev", callback_data=callback_builder(page - 1)))
    if page < total_pages:
        buttons.append(TelegramInlineButton(text="Next", callback_data=callback_builder(page + 1)))
    return buttons


def build_task_from_alert(alert: Alert, *, actor_id: str) -> Task:
    summary = "\n".join(alert.preview_lines)
    severity = _map_alert_severity(alert.severity)
    assigned_to = None
    assigned_role = None
    metadata = dict(alert.metadata)
    if metadata.get("suggested_assigned_user_id"):
        assigned_to = str(metadata["suggested_assigned_user_id"])
    if metadata.get("suggested_assigned_role"):
        assigned_role = str(metadata["suggested_assigned_role"])
    if not assigned_to:
        assigned_to = actor_id
    evidence_refs = _extract_evidence_refs(alert)
    if evidence_refs:
        metadata["evidence_links"] = evidence_refs
    metadata["alert_id"] = alert.alert_id
    metadata["alert_type"] = alert.alert_type
    metadata["data_updated_as_of"] = alert.data_updated_as_of.isoformat()
    return Task(
        tenant_id=alert.tenant_id,
        task_id=str(uuid4()),
        site_id=alert.site_id,
        title=alert.title,
        summary=summary,
        severity=severity,
        status="open",
        assigned_role=assigned_role,
        assigned_to_provider_user_id=assigned_to,
        created_at=datetime.now(timezone.utc),
        due_date=None,
        due_time_local=None,
        source_type="alert_inbox",
        source_record_id=alert.alert_id,
        source_draft_id=None,
        metadata=metadata,
    )


def build_task_meta_from_alert(alert: Alert, *, task_id: str) -> TaskMeta:
    return TaskMeta(
        tenant_id=alert.tenant_id,
        task_id=task_id,
        bucket=None,
        source_type="alert_inbox",
        routing_reason="alert_inbox",
        ack_required=False,
        ack_due_at=None,
        ack_status="not_required",
        escalation_level=0,
        last_escalated_at=None,
        repeat_signature=alert.alert_id,
        updated_at=datetime.now(timezone.utc),
    )


def _safe_policy(
    provider: AlertPolicyProvider | None, tenant_id: str, site_id: str | None
) -> Mapping[str, Any]:
    if not provider:
        return {}
    try:
        return provider(tenant_id, site_id) or {}
    except Exception:
        return {}


def _list_alerts_for_binding(
    alerts: list[Alert], tenant_id: str, binding: UserBinding
) -> list[Alert]:
    site_ids = set(binding.site_ids)
    filtered: list[Alert] = []
    for alert in alerts:
        if alert.tenant_id != tenant_id:
            continue
        if alert.assigned_to_user_id != binding.telegram_user_id:
            continue
        if alert.site_id and site_ids and alert.site_id not in site_ids:
            continue
        if alert.status in {
            ALERT_STATUS_SNOOZED,
            ALERT_STATUS_DISMISSED,
            ALERT_STATUS_TASK_CREATED,
        }:
            continue
        filtered.append(alert)
    return sorted(filtered, key=lambda item: _alert_sort_key(item, binding.telegram_user_id))


def _alert_sort_key(alert: Alert, actor_id: str) -> tuple:
    status = _display_status(alert, actor_id)
    status_rank = {"NEW": 0, "READ": 1}.get(status, 2)
    updated = alert.data_updated_as_of
    return (status_rank, -updated.timestamp())


def _display_status(alert: Alert, actor_id: str) -> str:
    if alert.status == ALERT_STATUS_ASSIGNED and alert.assigned_to_user_id == actor_id:
        return "NEW"
    return alert.status


def _badge_count(alerts: list[Alert], actor_id: str, settings: AlertsInboxSettings) -> int:
    count = 0
    for alert in alerts:
        status = _display_status(alert, actor_id)
        if status == ALERT_STATUS_NEW:
            count += 1
            continue
        if settings.badge_counts_include_read_unhandled and status == ALERT_STATUS_READ:
            count += 1
    return count


def _extract_evidence_refs(alert: Alert) -> list[str]:
    refs: list[str] = []
    for ref in alert.evidence_refs:
        cleaned = str(ref).strip()
        if cleaned:
            refs.append(cleaned)
    bundle = alert.metadata.get("evidence_bundle")
    if isinstance(bundle, Mapping):
        links = bundle.get("evidence_links")
        if isinstance(links, list):
            for item in links:
                if not isinstance(item, Mapping):
                    continue
                uri = item.get("uri")
                if isinstance(uri, str) and uri.strip():
                    refs.append(uri.strip())
    return list(dict.fromkeys(refs))


def _dismiss_allowed(severity: str, allow_dismiss: Mapping[str, bool]) -> bool:
    key = severity.strip().lower()
    if key in allow_dismiss:
        return bool(allow_dismiss[key])
    mapping = {"p0": "safety", "p1": "urgent", "p2": "warning", "p3": "info"}
    mapped = mapping.get(key)
    if mapped and mapped in allow_dismiss:
        return bool(allow_dismiss[mapped])
    return False


def _map_alert_severity(severity: str) -> str:
    mapping = {
        "info": "P3",
        "warning": "P2",
        "urgent": "P1",
        "safety": "P0",
    }
    cleaned = severity.strip()
    key = cleaned.lower()
    if key in mapping:
        return mapping[key]
    upper = cleaned.upper()
    if upper in {"P0", "P1", "P2", "P3"}:
        return upper
    return "P2"


def _extract_assignee_id(text: str) -> str | None:
    cleaned = text.strip()
    if cleaned.lower().startswith("user:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    cleaned = cleaned.split()[0] if cleaned else ""
    return cleaned or None


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _default_site(binding: UserBinding) -> str | None:
    if len(binding.site_ids) == 1:
        return binding.site_ids[0]
    return None
