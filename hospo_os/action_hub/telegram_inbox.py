from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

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
from hospo_os.action_hub.candidates import Candidate, CandidateStore
from hospo_os.action_hub.task_drafts import TaskDraft, TaskDraftStore, is_draft_expired
from hospo_os.action_hub.tasks import Task, TaskStore
from hospo_os.action_hub.telegram_alerts import (
    AlertListSettings,
    alert_list_settings_from_policy,
    alerts_inbox_settings_from_policy,
    render_alert_detail,
    render_alert_list,
)
from hospo_os.action_hub.telegram_confirmation import (
    build_confirmation_buttons,
    build_task_card_preview,
)
from hospo_os.action_hub.telegram_inbox_constants import (
    INBOX_BACK_ACTION,
    INBOX_FILTER_ALL,
    INBOX_FILTER_DRAFTS,
    INBOX_FILTER_REASSIGN,
    INBOX_FILTER_TRIAGE,
    INBOX_ITEM_ACTION,
    INBOX_KIND_ALERT,
    INBOX_KIND_DRAFT,
    INBOX_KIND_REASSIGN,
    INBOX_KIND_TRIAGE,
    INBOX_LIST_ACTION,
    INBOX_OPEN_ACTION,
    INBOX_TAB_ALERTS,
    INBOX_TAB_REVIEW,
    build_inbox_back_callback,
    build_inbox_item_callback,
    build_inbox_list_callback,
)
from hospo_os.action_hub.telegram_triage import (
    PENDING_TRIAGE_STATUSES,
    build_triage_action_buttons,
)
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.auth.rbac import normalize_role
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton
from hospo_os.telegram.message_builder import shared_builder

INBOX_DEFAULT_PAGE_SIZE = 3
INBOX_DEFAULT_MAX_PAGES = 20

AlertPolicyProvider = Callable[[str, str | None], Mapping[str, Any]]


@dataclass(frozen=True)
class InboxListSettings:
    page_size: int
    max_pages: int


@dataclass(frozen=True)
class ReviewItem:
    kind: str
    item_id: str
    label: str
    created_at: datetime
    site_id: str | None


class TelegramInboxService:
    def __init__(
        self,
        *,
        alert_store: AlertStore | None,
        candidate_store: CandidateStore | None,
        draft_store: TaskDraftStore | None,
        task_store: TaskStore | None,
        telegram_client: TelegramClient,
        audit_log: AuditLogStore,
        identity_store: IdentityStore,
        policy_provider: AlertPolicyProvider | None,
    ) -> None:
        self._alert_store = alert_store
        self._candidate_store = candidate_store
        self._draft_store = draft_store
        self._task_store = task_store
        self._telegram = telegram_client
        self._audit_log = audit_log
        self._identity_store = identity_store
        self._policy_provider = policy_provider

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
        command = _parse_command(text)
        if command == "/inbox":
            filter_key = INBOX_FILTER_ALL
        elif command == "/drafts":
            filter_key = INBOX_FILTER_DRAFTS
        elif command == "/triage":
            filter_key = INBOX_FILTER_TRIAGE
        else:
            return None
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Please complete onboarding before using Inbox.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=actor_id,
                action="inbox_list",
                status="denied",
                message="User not onboarded",
                payload={"command": command},
            )
            return {"command": command.lstrip("/"), "status": "denied"}

        resolved_site_id = site_id or _default_site(binding)
        tab = INBOX_TAB_REVIEW
        page = 1
        text_out, buttons, page_info = self._render_list(
            tenant_id=tenant_id,
            actor_id=actor_id,
            binding=binding,
            tab=tab,
            page=page,
            filter_key=filter_key,
        )
        message = self._telegram.send_message(
            chat_id=chat_id,
            text=text_out,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="inbox_list",
            status="success",
            message=None,
            payload={
                "command": command,
                "tab": tab,
                "filter": filter_key,
                "page": page_info["page"],
                "page_size": page_info["page_size"],
                "total_items": page_info["total_items"],
                "total_pages": page_info["total_pages"],
                "message_id": message.message_id,
            },
        )
        return {"command": command.lstrip("/"), "status": "sent", **page_info}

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
        if action == INBOX_OPEN_ACTION and len(parts) >= 3:
            tab = parts[1].strip() or INBOX_TAB_REVIEW
            filter_key = parts[2].strip() or INBOX_FILTER_ALL
            return self._handle_open(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                tab=tab,
                filter_key=filter_key,
            )
        if action == INBOX_LIST_ACTION and len(parts) >= 4:
            tab = parts[1].strip() or INBOX_TAB_REVIEW
            page = _safe_int(parts[2], 1)
            filter_key = parts[3].strip() or INBOX_FILTER_ALL
            return self._handle_list_page(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                tab=tab,
                page=page,
                filter_key=filter_key,
            )
        if action == INBOX_ITEM_ACTION and len(parts) >= 6:
            tab = parts[1].strip() or INBOX_TAB_REVIEW
            kind = parts[2].strip()
            item_id = parts[3].strip()
            page = _safe_int(parts[4], 1)
            filter_key = parts[5].strip() or INBOX_FILTER_ALL
            return self._handle_open_item(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                tab=tab,
                kind=kind,
                item_id=item_id,
                page=page,
                filter_key=filter_key,
            )
        if action == INBOX_BACK_ACTION and len(parts) >= 5:
            tab = parts[1].strip() or INBOX_TAB_ALERTS
            item_id = parts[2].strip()
            page = _safe_int(parts[3], 1)
            filter_key = parts[4].strip() or INBOX_FILTER_ALL
            return self._handle_back(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                tab=tab,
                item_id=item_id,
                page=page,
                filter_key=filter_key,
            )
        return None

    def _handle_open(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        tab: str,
        filter_key: str,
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
        page = 1
        text_out, buttons, page_info = self._render_list(
            tenant_id=tenant_id,
            actor_id=actor_id,
            binding=binding,
            tab=tab,
            page=page,
            filter_key=filter_key,
        )
        message = self._telegram.send_message(
            chat_id=chat_id,
            text=text_out,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=_default_site(binding),
            actor_id=actor_id,
            action="inbox_list",
            status="success",
            message=None,
            payload={
                "tab": tab,
                "filter": filter_key,
                "page": page_info["page"],
                "page_size": page_info["page_size"],
                "total_items": page_info["total_items"],
                "total_pages": page_info["total_pages"],
                "message_id": message.message_id,
            },
        )
        return {"status": "sent", **page_info}

    def _handle_list_page(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        tab: str,
        page: int,
        filter_key: str,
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
        text_out, buttons, page_info = self._render_list(
            tenant_id=tenant_id,
            actor_id=actor_id,
            binding=binding,
            tab=tab,
            page=page,
            filter_key=filter_key,
        )
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=text_out,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=_default_site(binding),
            actor_id=actor_id,
            action="inbox_list_page",
            status="success",
            message=None,
            payload={
                "tab": tab,
                "filter": filter_key,
                "page": page_info["page"],
                "total_pages": page_info["total_pages"],
            },
        )
        return {"status": "updated", **page_info}

    def _handle_open_item(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        tab: str,
        kind: str,
        item_id: str,
        page: int,
        filter_key: str,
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
        if tab == INBOX_TAB_ALERTS and kind == INBOX_KIND_ALERT:
            return self._open_alert_detail(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                alert_id=item_id,
                page=page,
                filter_key=filter_key,
                binding=binding,
            )
        if tab == INBOX_TAB_REVIEW:
            return self._open_review_detail(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                kind=kind,
                item_id=item_id,
                page=page,
                filter_key=filter_key,
                binding=binding,
            )
        return {"status": "ignored"}

    def _render_list(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
        tab: str,
        page: int,
        filter_key: str,
    ) -> tuple[str, list[list[TelegramInlineButton]] | None, dict[str, Any]]:
        builder = shared_builder()
        settings = self._resolve_inbox_settings(tenant_id, _default_site(binding))
        if tab == INBOX_TAB_ALERTS:
            text_out, buttons, page_info = self._render_alerts_tab(
                tenant_id=tenant_id,
                actor_id=actor_id,
                binding=binding,
                page=page,
                filter_key=filter_key,
                settings=settings,
            )
            return builder.prepare(text_out), buttons, page_info
        text_out, buttons, page_info = self._render_review_tab(
            tenant_id=tenant_id,
            actor_id=actor_id,
            binding=binding,
            page=page,
            filter_key=filter_key,
            settings=settings,
        )
        return builder.prepare(text_out), buttons, page_info

    def _render_alerts_tab(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
        page: int,
        filter_key: str,
        settings: InboxListSettings,
    ) -> tuple[str, list[list[TelegramInlineButton]] | None, dict[str, Any]]:
        tabs = build_inbox_tabs(
            active_tab=INBOX_TAB_ALERTS,
            filter_key=filter_key,
        )
        if not self._alert_store:
            text = "Inbox Alerts\nAlerts inbox unavailable."
            return text, tabs, _empty_page_info(settings)

        policy = _safe_policy(self._policy_provider, tenant_id, _default_site(binding))
        inbox_settings = alerts_inbox_settings_from_policy(policy)
        if not inbox_settings.enabled:
            text = "Inbox Alerts\nAlerts inbox is disabled."
            return text, tabs, _empty_page_info(settings)

        alert_settings = _clamp_alert_list_settings(
            alert_list_settings_from_policy(policy), settings
        )
        alerts = _list_alerts_for_binding(self._alert_store.list_all(), tenant_id, binding)
        text, buttons, page_info = render_alert_list(
            alerts,
            page,
            alert_settings,
            actor_id,
            open_callback_builder=lambda alert, current_page: build_inbox_item_callback(
                INBOX_TAB_ALERTS,
                INBOX_KIND_ALERT,
                alert.alert_id,
                current_page,
                filter_key,
            ),
            page_callback_builder=lambda target_page: build_inbox_list_callback(
                INBOX_TAB_ALERTS,
                target_page,
                filter_key,
            ),
        )
        buttons = _prepend_tabs(buttons, tabs)
        page_info.update({"page_size": alert_settings.page_size, "total_items": len(alerts)})
        return text, buttons, page_info

    def _render_review_tab(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
        page: int,
        filter_key: str,
        settings: InboxListSettings,
    ) -> tuple[str, list[list[TelegramInlineButton]] | None, dict[str, Any]]:
        items = self._collect_review_items(tenant_id, actor_id, binding, filter_key)
        page_size = settings.page_size
        pages = shared_builder().paginate(items, page_size)
        total_pages = max(1, len(pages)) if items else 1
        total_pages = min(total_pages, settings.max_pages)
        page = max(1, min(page, total_pages))
        start = (page - 1) * page_size
        page_items = pages[page - 1] if pages else []
        title = _review_title(filter_key)
        lines = [f"{title} (page {page}/{total_pages})"]
        if not page_items:
            lines.append("No items to review.")
        else:
            for idx, item in enumerate(page_items, start=start + 1):
                lines.append(f"{idx}. {item.label}")
        if items and len(items) > page_size * total_pages:
            lines.append("More items available. Review in the dashboard.")
            view_more = shared_builder().view_more_line()
            if view_more:
                lines.append(view_more)

        buttons: list[list[TelegramInlineButton]] = []
        for idx, item in enumerate(page_items, start=start + 1):
            buttons.append(
                [
                    TelegramInlineButton(
                        text=f"Open {idx}",
                        callback_data=build_inbox_item_callback(
                            INBOX_TAB_REVIEW, item.kind, item.item_id, page, filter_key
                        ),
                    )
                ]
            )
        pagination = _build_inbox_pagination_buttons(
            tab=INBOX_TAB_REVIEW,
            page=page,
            total_pages=total_pages,
            filter_key=filter_key,
        )
        if pagination:
            buttons.append(pagination)
        tabs = build_inbox_tabs(active_tab=INBOX_TAB_REVIEW, filter_key=filter_key)
        reply_markup = _prepend_tabs(buttons or None, tabs)
        page_info = {
            "page": page,
            "total_pages": total_pages,
            "page_size": page_size,
            "total_items": len(items),
        }
        return "\n".join(lines), reply_markup, page_info

    def _open_alert_detail(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        chat_id: str,
        message_id: str,
        alert_id: str,
        page: int,
        filter_key: str,
        binding: UserBinding,
    ) -> dict[str, Any]:
        if not self._alert_store:
            self._telegram.send_message(chat_id=actor_id, text="Alerts inbox unavailable.")
            return {"status": "unavailable"}
        alert = self._alert_store.get(tenant_id, alert_id)
        if not alert or alert.assigned_to_user_id != actor_id:
            self._telegram.send_message(chat_id=actor_id, text="Alert not found.")
            return {"status": "not_found", "alert_id": alert_id}

        now = datetime.now(timezone.utc)
        if alert.last_viewed_at is None:
            alert = _touch_alert(alert, last_viewed_at=now)
            self._alert_store.update(alert)

        policy = _safe_policy(self._policy_provider, tenant_id, alert.site_id)
        settings = alerts_inbox_settings_from_policy(policy)
        text, buttons = render_alert_detail(
            alert,
            settings,
            page,
            back_callback_builder=lambda resolved_id, current_page: build_inbox_back_callback(
                INBOX_TAB_ALERTS,
                resolved_id,
                current_page,
                filter_key,
            ),
        )
        tabs = build_inbox_tabs(active_tab=INBOX_TAB_ALERTS, filter_key=filter_key)
        reply_markup = _prepend_tabs(buttons, tabs)
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=shared_builder().prepare(text),
            reply_markup=reply_markup,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=alert.site_id,
            actor_id=actor_id,
            action="inbox_alert_open",
            status="success",
            message=None,
            payload={"alert_id": alert.alert_id, "page": page},
        )
        return {"status": "opened", "alert_id": alert.alert_id}

    def _handle_back(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        tab: str,
        item_id: str,
        page: int,
        filter_key: str,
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
        if tab == INBOX_TAB_ALERTS and self._alert_store:
            alert = self._alert_store.get(tenant_id, item_id)
            if alert and alert.assigned_to_user_id == actor_id:
                if alert.status in {ALERT_STATUS_NEW, ALERT_STATUS_ASSIGNED}:
                    updated = Alert(
                        tenant_id=alert.tenant_id,
                        alert_id=alert.alert_id,
                        site_id=alert.site_id,
                        alert_type=alert.alert_type,
                        source_agent=alert.source_agent,
                        severity=alert.severity,
                        title=alert.title,
                        preview_lines=alert.preview_lines,
                        data_updated_as_of=alert.data_updated_as_of,
                        evidence_refs=alert.evidence_refs,
                        status=ALERT_STATUS_READ,
                        assigned_to_user_id=alert.assigned_to_user_id,
                        created_at=alert.created_at,
                        snoozed_until=alert.snoozed_until,
                        handled_at=alert.handled_at,
                        linked_task_id=alert.linked_task_id,
                        last_viewed_at=datetime.now(timezone.utc),
                        metadata=dict(alert.metadata),
                    )
                    self._alert_store.update(updated)
        text_out, buttons, page_info = self._render_list(
            tenant_id=tenant_id,
            actor_id=actor_id,
            binding=binding,
            tab=tab,
            page=page,
            filter_key=filter_key,
        )
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=text_out,
            reply_markup=buttons,
        )
        return {"status": "back", **page_info}

    def _open_review_detail(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        chat_id: str,
        message_id: str,
        kind: str,
        item_id: str,
        page: int,
        filter_key: str,
        binding: UserBinding,
    ) -> dict[str, Any]:
        tabs = build_inbox_tabs(active_tab=INBOX_TAB_REVIEW, filter_key=filter_key)
        back_button = [
            TelegramInlineButton(
                text="Back",
                callback_data=build_inbox_list_callback(INBOX_TAB_REVIEW, page, filter_key),
            )
        ]
        builder = shared_builder()
        if kind == INBOX_KIND_DRAFT:
            draft = self._draft_store.get(tenant_id, item_id) if self._draft_store else None
            if not draft or not _draft_visible_to_actor(draft, binding, actor_id):
                self._telegram.send_message(chat_id=actor_id, text="Draft not found.")
                return {"status": "not_found", "draft_id": item_id}
            text = builder.prepare(build_task_card_preview(draft))
            buttons = build_confirmation_buttons(draft.draft_id)
            buttons.append(back_button)
            reply_markup = _prepend_tabs(buttons, tabs)
            self._telegram.edit_message(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=draft.site_id,
                actor_id=actor_id,
                action="inbox_draft_open",
                status="success",
                message=None,
                payload={"draft_id": draft.draft_id},
            )
            return {"status": "opened", "draft_id": draft.draft_id}

        if kind == INBOX_KIND_TRIAGE:
            candidate = (
                self._candidate_store.get(tenant_id, item_id) if self._candidate_store else None
            )
            if not candidate or not _candidate_visible_to_actor(candidate, binding, actor_id):
                self._telegram.send_message(chat_id=actor_id, text="Candidate not found.")
                return {"status": "not_found", "candidate_id": item_id}
            triage_role = self._resolve_triage_role(tenant_id, candidate.site_id)
            if not triage_role or not _binding_has_role(binding, triage_role):
                self._telegram.send_message(
                    chat_id=actor_id,
                    text="You are not permitted to triage candidates.",
                )
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=candidate.site_id,
                    actor_id=actor_id,
                    action="inbox_triage_open",
                    status="denied",
                    message="Actor not triage owner",
                    payload={"candidate_id": candidate.candidate_id},
                )
                return {"status": "denied", "candidate_id": candidate.candidate_id}
            text = builder.prepare(build_candidate_detail(candidate))
            buttons = build_triage_action_buttons(candidate.candidate_id)
            buttons.append(back_button)
            reply_markup = _prepend_tabs(buttons, tabs)
            self._telegram.edit_message(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="inbox_triage_open",
                status="success",
                message=None,
                payload={"candidate_id": candidate.candidate_id},
            )
            return {"status": "opened", "candidate_id": candidate.candidate_id}

        if kind == INBOX_KIND_REASSIGN:
            task = self._task_store.get(tenant_id, item_id) if self._task_store else None
            if not task or not _reassign_visible_to_actor(
                task, binding, actor_id, self._resolve_triage_role(tenant_id, task.site_id)
            ):
                self._telegram.send_message(chat_id=actor_id, text="Reassign request not found.")
                return {"status": "not_found", "task_id": item_id}
            text = builder.prepare(build_reassign_detail(task))
            reply_markup = _prepend_tabs([back_button], tabs)
            self._telegram.edit_message(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id,
                action="inbox_reassign_open",
                status="success",
                message=None,
                payload={"task_id": task.task_id},
            )
            return {"status": "opened", "task_id": task.task_id}

        return {"status": "ignored"}

    def _collect_review_items(
        self,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
        filter_key: str,
    ) -> list[ReviewItem]:
        items: list[ReviewItem] = []
        if filter_key in {INBOX_FILTER_ALL, INBOX_FILTER_DRAFTS}:
            items.extend(self._list_pending_drafts(tenant_id, actor_id, binding))
        if filter_key in {INBOX_FILTER_ALL, INBOX_FILTER_TRIAGE}:
            items.extend(self._list_pending_triage(tenant_id, actor_id, binding))
        if filter_key in {INBOX_FILTER_ALL, INBOX_FILTER_REASSIGN}:
            items.extend(self._list_reassign_requests(tenant_id, actor_id, binding))
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    def _list_pending_drafts(
        self,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
    ) -> list[ReviewItem]:
        if not self._draft_store:
            return []
        now = datetime.now(timezone.utc)
        site_ids = set(binding.site_ids)
        items: list[ReviewItem] = []
        for draft in self._draft_store.list_all():
            if draft.tenant_id != tenant_id:
                continue
            if draft.status != "pending_confirm":
                continue
            if is_draft_expired(draft, now):
                continue
            if draft.created_by_provider_user_id != actor_id:
                continue
            if draft.site_id and site_ids and draft.site_id not in site_ids:
                continue
            title = _draft_title(draft)
            label = f"Draft • {title}"
            items.append(
                ReviewItem(
                    kind=INBOX_KIND_DRAFT,
                    item_id=draft.draft_id,
                    label=label,
                    created_at=_ensure_dt(draft.created_at),
                    site_id=draft.site_id,
                )
            )
        return items

    def _list_pending_triage(
        self,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
    ) -> list[ReviewItem]:
        if not self._candidate_store:
            return []
        triage_role = self._resolve_triage_role(tenant_id, _default_site(binding))
        if not triage_role or not _binding_has_role(binding, triage_role):
            return []
        site_ids = set(binding.site_ids)
        items: list[ReviewItem] = []
        for candidate in self._candidate_store.list_all():
            if candidate.tenant_id != tenant_id:
                continue
            if candidate.status not in PENDING_TRIAGE_STATUSES:
                continue
            if candidate.site_id and site_ids and candidate.site_id not in site_ids:
                continue
            title = _candidate_title(candidate)
            severity = _candidate_severity(candidate)
            label = f"Triage • [{severity}] {title}"
            items.append(
                ReviewItem(
                    kind=INBOX_KIND_TRIAGE,
                    item_id=candidate.candidate_id,
                    label=label,
                    created_at=_ensure_dt(candidate.created_at),
                    site_id=candidate.site_id,
                )
            )
        return items

    def _list_reassign_requests(
        self,
        tenant_id: str,
        actor_id: str,
        binding: UserBinding,
    ) -> list[ReviewItem]:
        if not self._task_store:
            return []
        triage_role = self._resolve_triage_role(tenant_id, _default_site(binding))
        if not triage_role or not _binding_has_role(binding, triage_role):
            return []
        site_ids = set(binding.site_ids)
        items: list[ReviewItem] = []
        for task in self._task_store.list_all():
            if task.tenant_id != tenant_id:
                continue
            if task.status not in {"open", "in_progress", "blocked"}:
                continue
            if task.site_id and site_ids and task.site_id not in site_ids:
                continue
            request = _latest_reassign_request(task)
            if not request:
                continue
            actor = request.get("actor_id")
            label = (
                f"Reassign • {task.title} (from {actor})" if actor else f"Reassign • {task.title}"
            )
            items.append(
                ReviewItem(
                    kind=INBOX_KIND_REASSIGN,
                    item_id=task.task_id,
                    label=label,
                    created_at=_parse_datetime(request.get("created_at"))
                    or _ensure_dt(task.created_at),
                    site_id=task.site_id,
                )
            )
        return items

    def _resolve_inbox_settings(self, tenant_id: str, site_id: str | None) -> InboxListSettings:
        policy = _safe_policy(self._policy_provider, tenant_id, site_id)
        capture = policy.get("capture") if isinstance(policy, Mapping) else None
        capture = capture if isinstance(capture, Mapping) else {}
        telegram = capture.get("telegram") if isinstance(capture, Mapping) else None
        telegram = telegram if isinstance(telegram, Mapping) else {}
        inbox_list = telegram.get("inbox_list") if isinstance(telegram, Mapping) else None
        inbox_list = inbox_list if isinstance(inbox_list, Mapping) else {}
        page_size = _safe_int(inbox_list.get("page_size"), INBOX_DEFAULT_PAGE_SIZE)
        max_pages = _safe_int(inbox_list.get("max_pages"), INBOX_DEFAULT_MAX_PAGES)
        page_size = max(3, min(page_size, 5))
        max_pages = max(1, min(max_pages, 100))
        return InboxListSettings(page_size=page_size, max_pages=max_pages)

    def _resolve_triage_role(self, tenant_id: str, site_id: str | None) -> str | None:
        policy = _safe_policy(self._policy_provider, tenant_id, site_id)
        routing = policy.get("routing") if isinstance(policy, Mapping) else None
        routing = routing if isinstance(routing, Mapping) else {}
        role = routing.get("triage_owner_role")
        if not role:
            return None
        return str(role)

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


def build_inbox_tabs(active_tab: str, filter_key: str) -> list[list[TelegramInlineButton]]:
    review_label = "Review"
    alerts_label = "Alerts"
    if active_tab == INBOX_TAB_REVIEW:
        review_label = "Review ✅"
    if active_tab == INBOX_TAB_ALERTS:
        alerts_label = "Alerts ✅"
    return [
        [
            TelegramInlineButton(
                text=review_label,
                callback_data=build_inbox_list_callback(INBOX_TAB_REVIEW, 1, filter_key),
            ),
            TelegramInlineButton(
                text=alerts_label,
                callback_data=build_inbox_list_callback(INBOX_TAB_ALERTS, 1, filter_key),
            ),
        ]
    ]


def build_candidate_detail(candidate: Candidate) -> str:
    payload = candidate.candidate_task_json
    title = _candidate_title(candidate)
    severity = _candidate_severity(candidate)
    summary = str(payload.get("summary") or "").strip()
    lines = [
        "Triage Candidate",
        f"Title: {title}",
        f"Severity: {severity}",
    ]
    if summary:
        lines.append(f"Summary: {summary}")
    if candidate.site_id:
        lines.append(f"Site: {candidate.site_id}")
    lines.append(f"Candidate ID: {candidate.candidate_id}")
    return "\n".join(lines)


def build_reassign_detail(task: Task) -> str:
    request = _latest_reassign_request(task) or {}
    reason = str(request.get("reason") or "")
    suggested_role = request.get("suggested_role")
    actor = request.get("actor_id")
    lines = [
        "Reassign Request",
        f"Task: {task.title}",
        f"Task ID: {task.task_id}",
    ]
    if actor:
        lines.append(f"Requested by: {actor}")
    if reason:
        lines.append(f"Reason: {reason}")
    if suggested_role:
        lines.append(f"Suggested role: {suggested_role}")
    return "\n".join(lines)


def _prepend_tabs(
    buttons: list[list[TelegramInlineButton]] | None,
    tabs: list[list[TelegramInlineButton]] | None,
) -> list[list[TelegramInlineButton]] | None:
    if not tabs:
        return buttons
    combined: list[list[TelegramInlineButton]] = []
    combined.extend(tabs)
    if buttons:
        combined.extend(buttons)
    return combined


def _build_inbox_pagination_buttons(
    *,
    tab: str,
    page: int,
    total_pages: int,
    filter_key: str,
) -> list[TelegramInlineButton]:
    buttons: list[TelegramInlineButton] = []
    if total_pages <= 1:
        return buttons
    if page > 1:
        buttons.append(
            TelegramInlineButton(
                text="Prev",
                callback_data=build_inbox_list_callback(tab, page - 1, filter_key),
            )
        )
    if page < total_pages:
        buttons.append(
            TelegramInlineButton(
                text="Next",
                callback_data=build_inbox_list_callback(tab, page + 1, filter_key),
            )
        )
    return buttons


def _safe_policy(
    provider: AlertPolicyProvider | None, tenant_id: str, site_id: str | None
) -> Mapping[str, Any]:
    if not provider:
        return {}
    try:
        return provider(tenant_id, site_id) or {}
    except Exception:
        return {}


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _default_site(binding: UserBinding) -> str | None:
    if len(binding.site_ids) == 1:
        return binding.site_ids[0]
    return None


def _binding_has_role(binding: UserBinding, required_role: str) -> bool:
    required = normalize_role(required_role)
    return any(normalize_role(role) == required for role in binding.roles)


def _parse_command(text: str) -> str:
    cleaned = text.strip().split()
    if not cleaned:
        return ""
    return cleaned[0].split("@", 1)[0].lower()


def _review_title(filter_key: str) -> str:
    if filter_key == INBOX_FILTER_TRIAGE:
        return "Inbox Review (Triage)"
    if filter_key == INBOX_FILTER_DRAFTS:
        return "Inbox Review (Drafts)"
    if filter_key == INBOX_FILTER_REASSIGN:
        return "Inbox Review (Reassign)"
    return "Inbox Review"


def _draft_title(draft: TaskDraft) -> str:
    payload = draft.draft_task_json
    title = payload.get("title") if isinstance(payload, Mapping) else None
    if isinstance(title, str) and title.strip():
        return title.strip()
    return "Draft requires review"


def _candidate_title(candidate: Candidate) -> str:
    payload = candidate.candidate_task_json
    title = payload.get("title") if isinstance(payload, Mapping) else None
    if isinstance(title, str) and title.strip():
        return title.strip()
    return "Candidate requires review"


def _candidate_severity(candidate: Candidate) -> str:
    payload = candidate.candidate_task_json
    severity = payload.get("suggested_severity") if isinstance(payload, Mapping) else None
    return str(severity or "P2")


def _ensure_dt(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _latest_reassign_request(task: Task) -> Mapping[str, Any] | None:
    metadata = task.metadata if isinstance(task.metadata, Mapping) else {}
    requests = metadata.get("reassign_requests")
    if not isinstance(requests, list) or not requests:
        return None
    parsed = []
    for request in requests:
        if not isinstance(request, Mapping):
            continue
        created_at = _parse_datetime(request.get("created_at"))
        parsed.append((created_at or _ensure_dt(task.created_at), request))
    if not parsed:
        return None
    parsed.sort(key=lambda pair: pair[0], reverse=True)
    return parsed[0][1]


def _reassign_visible_to_actor(
    task: Task,
    binding: UserBinding,
    actor_id: str,
    triage_role: str | None,
) -> bool:
    if not triage_role or not _binding_has_role(binding, triage_role):
        return False
    site_ids = set(binding.site_ids)
    if task.site_id and site_ids and task.site_id not in site_ids:
        return False
    return _latest_reassign_request(task) is not None


def _candidate_visible_to_actor(candidate: Candidate, binding: UserBinding, actor_id: str) -> bool:
    site_ids = set(binding.site_ids)
    if candidate.site_id and site_ids and candidate.site_id not in site_ids:
        return False
    return candidate.status in PENDING_TRIAGE_STATUSES


def _draft_visible_to_actor(draft: TaskDraft, binding: UserBinding, actor_id: str) -> bool:
    if draft.created_by_provider_user_id != actor_id:
        return False
    site_ids = set(binding.site_ids)
    if draft.site_id and site_ids and draft.site_id not in site_ids:
        return False
    if draft.status != "pending_confirm":
        return False
    if is_draft_expired(draft, datetime.now(timezone.utc)):
        return False
    return True


def _touch_alert(alert: Alert, *, last_viewed_at: datetime | None = None) -> Alert:
    return Alert(
        tenant_id=alert.tenant_id,
        alert_id=alert.alert_id,
        site_id=alert.site_id,
        alert_type=alert.alert_type,
        source_agent=alert.source_agent,
        severity=alert.severity,
        title=alert.title,
        preview_lines=alert.preview_lines,
        data_updated_as_of=alert.data_updated_as_of,
        evidence_refs=alert.evidence_refs,
        status=alert.status,
        assigned_to_user_id=alert.assigned_to_user_id,
        created_at=alert.created_at,
        snoozed_until=alert.snoozed_until,
        handled_at=alert.handled_at,
        linked_task_id=alert.linked_task_id,
        last_viewed_at=last_viewed_at or alert.last_viewed_at,
        metadata=dict(alert.metadata),
    )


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


def _clamp_alert_list_settings(
    settings: AlertListSettings,
    inbox_settings: InboxListSettings,
) -> AlertListSettings:
    page_size = max(3, min(settings.page_size, 5))
    max_pages = max(1, min(settings.max_pages, inbox_settings.max_pages))
    return AlertListSettings(page_size=page_size, max_pages=max_pages)


def _empty_page_info(settings: InboxListSettings) -> dict[str, Any]:
    return {
        "page": 1,
        "total_pages": 1,
        "page_size": settings.page_size,
        "total_items": 0,
    }
