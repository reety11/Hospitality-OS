from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from hospo_os.action_hub.candidates import (
    Candidate,
    CandidateStore,
    build_task_from_candidate,
    build_task_meta_from_candidate,
)
from hospo_os.action_hub.tasks import Task, TaskMetaStore, TaskStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.auth.rbac import normalize_role
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton
from hospo_os.telegram.message_builder import shared_builder

TRIAGE_ACCEPT_ACTION = "triage_accept"
TRIAGE_MERGE_ACTION = "triage_merge"
TRIAGE_DISMISS_ACTION = "triage_dismiss"
TRIAGE_DISMISS_REASON_ACTION = "triage_dismiss_reason"
TRIAGE_PAGE_ACTION = "triage_page"

TRIAGE_LIST_KIND = "triage"

DEFAULT_TRIAGE_LIST_PAGE_SIZE = 5
DEFAULT_TRIAGE_LIST_MAX_PAGES = 20

PENDING_TRIAGE_STATUSES = {"pending_triage", "pending"}

DISMISS_REASON_CODES = (
    ("not_actionable", "Not actionable"),
    ("duplicate", "Duplicate"),
    ("out_of_scope", "Out of scope"),
    ("other", "Other"),
)


@dataclass(frozen=True)
class TriageListSettings:
    page_size: int
    max_pages: int


@dataclass(frozen=True)
class TriageMergeSession:
    tenant_id: str
    actor_id: str
    candidate_id: str
    started_at: datetime


class TriageMergeSessionStore:
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], TriageMergeSession] = {}

    def start(self, session: TriageMergeSession) -> TriageMergeSession:
        key = (session.tenant_id, session.actor_id)
        self._sessions[key] = session
        return session

    def consume(self, tenant_id: str, actor_id: str) -> TriageMergeSession | None:
        key = (tenant_id, actor_id)
        return self._sessions.pop(key, None)

    def peek(self, tenant_id: str, actor_id: str) -> TriageMergeSession | None:
        return self._sessions.get((tenant_id, actor_id))


class TelegramTriageService:
    def __init__(
        self,
        *,
        candidate_store: CandidateStore,
        task_store: TaskStore,
        task_meta_store: TaskMetaStore,
        telegram_client: TelegramClient,
        audit_log: AuditLogStore,
        identity_store: IdentityStore,
        policy_provider: Callable[[str, str | None], Mapping[str, Any]] | None,
        merge_sessions: TriageMergeSessionStore,
    ) -> None:
        self._candidate_store = candidate_store
        self._task_store = task_store
        self._task_meta_store = task_meta_store
        self._telegram = telegram_client
        self._audit_log = audit_log
        self._identity_store = identity_store
        self._policy_provider = policy_provider
        self._merge_sessions = merge_sessions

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
        if not _is_triage_command(text):
            return None
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Please complete onboarding before using /triage.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=actor_id,
                action="triage_list",
                status="denied",
                message="User not onboarded",
                payload={"command": "/triage"},
            )
            return {"command": "triage", "status": "denied"}

        resolved_site_id = site_id or _default_site(binding)
        triage_role = self._resolve_triage_role(tenant_id, resolved_site_id)
        if not triage_role or not _binding_has_role(binding, triage_role):
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=resolved_site_id,
                actor_id=actor_id,
                action="triage_list",
                status="denied",
                message="Actor not triage owner",
                payload={"command": "/triage"},
            )
            return {"command": "triage", "status": "denied"}

        settings = self._resolve_list_settings(tenant_id, resolved_site_id)
        candidates = self._list_candidates_for_binding(tenant_id, binding)
        page = 1
        text_out, buttons, page_info = render_triage_list(candidates, page, settings)
        message = self._telegram.send_message(
            chat_id=chat_id,
            text=text_out,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="triage_list",
            status="success",
            message=None,
            payload={
                "command": "/triage",
                "page": page,
                "page_size": settings.page_size,
                "total_candidates": len(candidates),
                "total_pages": page_info["total_pages"],
                "message_id": message.message_id,
            },
        )
        return {"command": "triage", "status": "sent", **page_info}

    def handle_update_response(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        text: str,
    ) -> dict[str, Any] | None:
        session = self._merge_sessions.peek(tenant_id, actor_id)
        if not session:
            return None
        cleaned = text.strip()
        if not cleaned:
            self._telegram.send_message(chat_id=actor_id, text="Please provide a task ID.")
            return {"status": "invalid", "reason": "empty_task_id"}
        task_id = _parse_task_id(cleaned)
        if not task_id:
            self._telegram.send_message(chat_id=actor_id, text="Please provide a task ID.")
            return {"status": "invalid", "reason": "invalid_task_id"}

        candidate = self._candidate_store.get(tenant_id, session.candidate_id)
        if not candidate:
            self._telegram.send_message(chat_id=actor_id, text="Candidate not found.")
            self._merge_sessions.consume(tenant_id, actor_id)
            return {"status": "not_found", "candidate_id": session.candidate_id}
        if not self._actor_is_triage_owner(actor_id, tenant_id, candidate.site_id):
            self._merge_sessions.consume(tenant_id, actor_id)
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_merge",
                status="denied",
                message="Actor not triage owner",
                payload={"candidate_id": candidate.candidate_id},
            )
            return {"status": "denied", "candidate_id": candidate.candidate_id}

        task = self._task_store.get(tenant_id, task_id)
        if not task:
            self._telegram.send_message(chat_id=actor_id, text="Task not found.")
            return {"status": "not_found", "task_id": task_id}

        if candidate.status == "merged":
            self._merge_sessions.consume(tenant_id, actor_id)
            message = (
                f"Candidate already merged into task {candidate.resolved_task_id}."
                if candidate.resolved_task_id
                else "Candidate already merged."
            )
            self._telegram.send_message(chat_id=actor_id, text=message)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_merged",
                status="noop",
                message="Candidate already merged",
                payload={
                    "candidate_id": candidate.candidate_id,
                    "task_id": candidate.resolved_task_id or task_id,
                },
            )
            return {
                "status": "merged",
                "candidate_id": candidate.candidate_id,
                "task_id": candidate.resolved_task_id or task_id,
            }
        if candidate.status not in PENDING_TRIAGE_STATUSES:
            self._merge_sessions.consume(tenant_id, actor_id)
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate can no longer be merged.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_merge",
                status="invalid_state",
                message="Candidate not pending triage",
                payload={"candidate_id": candidate.candidate_id},
            )
            return {"status": "invalid_state", "candidate_id": candidate.candidate_id}

        updated_task = _merge_candidate_evidence(task, candidate)
        self._task_store.update(updated_task)
        updated_candidate = _mark_candidate(
            candidate,
            status="merged",
            resolved_task_id=task_id,
            dismissed_reason=None,
        )
        self._candidate_store.update(updated_candidate)
        self._merge_sessions.consume(tenant_id, actor_id)
        self._telegram.send_message(
            chat_id=actor_id,
            text=f"Candidate merged into task {task_id}.",
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=candidate.site_id,
            actor_id=actor_id,
            action="triage_merged",
            status="success",
            message=None,
            payload={
                "candidate_id": candidate.candidate_id,
                "task_id": task_id,
            },
        )
        return {"status": "merged", "candidate_id": candidate.candidate_id, "task_id": task_id}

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
        if action == TRIAGE_ACCEPT_ACTION and len(parts) == 2:
            return self._handle_accept(
                tenant_id=tenant_id,
                actor_id=actor_id,
                candidate_id=parts[1].strip(),
                chat_id=chat_id,
                message_id=message_id,
            )
        if action == TRIAGE_MERGE_ACTION and len(parts) == 2:
            return self._handle_merge_prompt(
                tenant_id=tenant_id,
                actor_id=actor_id,
                candidate_id=parts[1].strip(),
            )
        if action == TRIAGE_DISMISS_ACTION and len(parts) == 2:
            return self._handle_dismiss_prompt(
                tenant_id=tenant_id,
                actor_id=actor_id,
                candidate_id=parts[1].strip(),
            )
        if action == TRIAGE_DISMISS_REASON_ACTION and len(parts) == 3:
            return self._handle_dismiss(
                tenant_id=tenant_id,
                actor_id=actor_id,
                candidate_id=parts[1].strip(),
                reason=parts[2].strip(),
                chat_id=chat_id,
                message_id=message_id,
            )
        if action == TRIAGE_PAGE_ACTION and len(parts) == 2:
            page = _safe_int(parts[1].strip(), default=1)
            return self._handle_list_page(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                message_id=message_id,
                page=page,
            )
        return None

    def _handle_accept(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        candidate_id: str,
        chat_id: str | None,
        message_id: str | None,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        candidate = self._candidate_store.get(tenant_id, candidate_id)
        if not candidate:
            self._telegram.send_message(chat_id=actor_id, text="Candidate not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="triage_accept",
                status="not_found",
                message="Candidate not found",
                payload={"candidate_id": candidate_id},
            )
            return {"status": "not_found", "candidate_id": candidate_id}

        if not self._actor_is_triage_owner(actor_id, tenant_id, candidate.site_id):
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_accept",
                status="denied",
                message="Actor not triage owner",
                payload={"candidate_id": candidate_id},
            )
            return {"status": "denied", "candidate_id": candidate_id}

        if candidate.status == "accepted" and candidate.resolved_task_id:
            self._edit_triage_message(
                chat_id,
                message_id,
                f"Candidate already accepted (task {candidate.resolved_task_id}).",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_accepted",
                status="noop",
                message="Candidate already accepted",
                payload={
                    "candidate_id": candidate_id,
                    "task_id": candidate.resolved_task_id,
                },
            )
            return {
                "status": "accepted",
                "candidate_id": candidate_id,
                "task_id": candidate.resolved_task_id,
            }
        if candidate.status in {"merged", "dismissed"}:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate already triaged.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_accept",
                status="invalid_state",
                message="Candidate already triaged",
                payload={"candidate_id": candidate_id},
            )
            return {"status": "invalid_state", "candidate_id": candidate_id}
        if candidate.status not in PENDING_TRIAGE_STATUSES:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate can no longer be accepted.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_accept",
                status="invalid_state",
                message="Candidate not pending triage",
                payload={"candidate_id": candidate_id},
            )
            return {"status": "invalid_state", "candidate_id": candidate_id}

        task = build_task_from_candidate(
            candidate,
            assigned_to_provider_user_id=actor_id,
        )
        self._task_store.create(task)
        meta = build_task_meta_from_candidate(
            candidate,
            task_id=task.task_id,
            routing_reason="candidate_accept",
        )
        self._task_meta_store.upsert(meta)
        updated_candidate = _mark_candidate(
            candidate,
            status="accepted",
            resolved_task_id=task.task_id,
            dismissed_reason=None,
        )
        self._candidate_store.update(updated_candidate)
        self._edit_triage_message(chat_id, message_id, f"Candidate accepted (task {task.task_id}).")
        self._telegram.send_message(chat_id=actor_id, text="Task created from candidate.")
        self._log_audit(
            tenant_id=tenant_id,
            site_id=candidate.site_id,
            actor_id=actor_id,
            action="triage_accepted",
            status="success",
            message=None,
            payload={"candidate_id": candidate_id, "task_id": task.task_id},
        )
        return {"status": "accepted", "candidate_id": candidate_id, "task_id": task.task_id}

    def _handle_merge_prompt(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        candidate_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        candidate = self._candidate_store.get(tenant_id, candidate_id)
        if not candidate:
            self._telegram.send_message(chat_id=actor_id, text="Candidate not found.")
            return {"status": "not_found", "candidate_id": candidate_id}
        if not self._actor_is_triage_owner(actor_id, tenant_id, candidate.site_id):
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            return {"status": "denied", "candidate_id": candidate_id}
        if candidate.status == "merged":
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate already merged.",
            )
            return {"status": "merged", "candidate_id": candidate_id}
        if candidate.status not in PENDING_TRIAGE_STATUSES:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate can no longer be merged.",
            )
            return {"status": "invalid_state", "candidate_id": candidate_id}

        session = TriageMergeSession(
            tenant_id=tenant_id,
            actor_id=actor_id,
            candidate_id=candidate_id,
            started_at=datetime.now(timezone.utc),
        )
        self._merge_sessions.start(session)
        self._telegram.send_message(
            chat_id=actor_id,
            text="Reply with the task ID to merge this candidate into.",
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=candidate.site_id,
            actor_id=actor_id,
            action="triage_merge_prompt",
            status="success",
            message=None,
            payload={"candidate_id": candidate_id},
        )
        return {"status": "prompted", "candidate_id": candidate_id}

    def _handle_dismiss_prompt(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        candidate_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        candidate = self._candidate_store.get(tenant_id, candidate_id)
        if not candidate:
            self._telegram.send_message(chat_id=actor_id, text="Candidate not found.")
            return {"status": "not_found", "candidate_id": candidate_id}
        if not self._actor_is_triage_owner(actor_id, tenant_id, candidate.site_id):
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            return {"status": "denied", "candidate_id": candidate_id}
        if candidate.status == "dismissed":
            self._telegram.send_message(chat_id=actor_id, text="Candidate already dismissed.")
            return {"status": "dismissed", "candidate_id": candidate_id}
        if candidate.status not in PENDING_TRIAGE_STATUSES:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate can no longer be dismissed.",
            )
            return {"status": "invalid_state", "candidate_id": candidate_id}

        self._telegram.send_message(
            chat_id=actor_id,
            text="Select a dismissal reason:",
            reply_markup=build_dismiss_reason_buttons(candidate_id),
        )
        return {"status": "prompted", "candidate_id": candidate_id}

    def _handle_dismiss(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        candidate_id: str,
        reason: str,
        chat_id: str | None,
        message_id: str | None,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        candidate = self._candidate_store.get(tenant_id, candidate_id)
        if not candidate:
            self._telegram.send_message(chat_id=actor_id, text="Candidate not found.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="triage_dismiss",
                status="not_found",
                message="Candidate not found",
                payload={"candidate_id": candidate_id, "reason": reason},
            )
            return {"status": "not_found", "candidate_id": candidate_id}
        if not self._actor_is_triage_owner(actor_id, tenant_id, candidate.site_id):
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_dismiss",
                status="denied",
                message="Actor not triage owner",
                payload={"candidate_id": candidate_id, "reason": reason},
            )
            return {"status": "denied", "candidate_id": candidate_id}
        if candidate.status == "dismissed":
            self._edit_triage_message(
                chat_id,
                message_id,
                "Candidate already dismissed.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_dismissed",
                status="noop",
                message="Candidate already dismissed",
                payload={"candidate_id": candidate_id, "reason": reason},
            )
            return {"status": "dismissed", "candidate_id": candidate_id}
        if candidate.status not in PENDING_TRIAGE_STATUSES:
            self._telegram.send_message(
                chat_id=actor_id,
                text="Candidate can no longer be dismissed.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=candidate.site_id,
                actor_id=actor_id,
                action="triage_dismiss",
                status="invalid_state",
                message="Candidate not pending triage",
                payload={"candidate_id": candidate_id, "reason": reason},
            )
            return {"status": "invalid_state", "candidate_id": candidate_id}

        resolved_reason = reason if reason else "unspecified"
        updated_candidate = _mark_candidate(
            candidate,
            status="dismissed",
            resolved_task_id=None,
            dismissed_reason=resolved_reason,
        )
        self._candidate_store.update(updated_candidate)
        self._edit_triage_message(chat_id, message_id, f"Candidate dismissed ({resolved_reason}).")
        self._log_audit(
            tenant_id=tenant_id,
            site_id=candidate.site_id,
            actor_id=actor_id,
            action="triage_dismissed",
            status="success",
            message=None,
            payload={"candidate_id": candidate_id, "reason": resolved_reason},
        )
        return {"status": "dismissed", "candidate_id": candidate_id, "reason": resolved_reason}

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
                text="Please complete onboarding before using /triage.",
            )
            return {"status": "denied"}
        resolved_site_id = _default_site(binding)
        triage_role = self._resolve_triage_role(tenant_id, resolved_site_id)
        if not triage_role or not _binding_has_role(binding, triage_role):
            self._telegram.send_message(
                chat_id=actor_id,
                text="You are not permitted to triage candidates.",
            )
            return {"status": "denied"}
        settings = self._resolve_list_settings(tenant_id, resolved_site_id)
        candidates = self._list_candidates_for_binding(tenant_id, binding)
        text_out, buttons, page_info = render_triage_list(candidates, page, settings)
        self._telegram.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=text_out,
            reply_markup=buttons,
        )
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            actor_id=actor_id,
            action="triage_list_page",
            status="success",
            message=None,
            payload={"page": page_info["page"], "total_pages": page_info["total_pages"]},
        )
        return {"status": "updated", **page_info}

    def _resolve_list_settings(self, tenant_id: str, site_id: str | None) -> TriageListSettings:
        policy: Mapping[str, Any] = {}
        if self._policy_provider:
            try:
                policy = self._policy_provider(tenant_id, site_id) or {}
            except Exception:
                policy = {}
        return triage_list_settings_from_policy(policy)

    def _resolve_binding(self, tenant_id: str, actor_id: str) -> UserBinding | None:
        try:
            return self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            return None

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

    def _list_candidates_for_binding(
        self,
        tenant_id: str,
        binding: UserBinding,
    ) -> list[Candidate]:
        site_ids = set(binding.site_ids)
        candidates = []
        for candidate in self._candidate_store.list_all():
            if candidate.tenant_id != tenant_id:
                continue
            if candidate.status not in PENDING_TRIAGE_STATUSES:
                continue
            if candidate.site_id and site_ids and candidate.site_id not in site_ids:
                continue
            candidates.append(candidate)
        return sorted(candidates, key=_candidate_sort_key)

    def _actor_is_triage_owner(
        self,
        actor_id: str,
        tenant_id: str,
        site_id: str | None,
    ) -> bool:
        binding = self._resolve_binding(tenant_id, actor_id)
        if not binding:
            return False
        triage_role = self._resolve_triage_role(tenant_id, site_id)
        if not triage_role:
            return False
        return _binding_has_role(binding, triage_role)

    def _edit_triage_message(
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


def triage_list_settings_from_policy(policy: Mapping[str, Any]) -> TriageListSettings:
    capture = policy.get("capture") if isinstance(policy, Mapping) else None
    capture = capture if isinstance(capture, Mapping) else {}
    telegram = capture.get("telegram") if isinstance(capture, Mapping) else None
    telegram = telegram if isinstance(telegram, Mapping) else {}
    triage_list = telegram.get("triage_list") if isinstance(telegram, Mapping) else None
    triage_list = triage_list if isinstance(triage_list, Mapping) else {}
    page_size = _safe_int(triage_list.get("page_size"), DEFAULT_TRIAGE_LIST_PAGE_SIZE)
    max_pages = _safe_int(triage_list.get("max_pages"), DEFAULT_TRIAGE_LIST_MAX_PAGES)
    page_size = max(1, min(page_size, 20))
    max_pages = max(1, min(max_pages, 100))
    return TriageListSettings(page_size=page_size, max_pages=max_pages)


def render_triage_list(
    candidates: list[Candidate],
    page: int,
    settings: TriageListSettings,
) -> tuple[str, list[list[TelegramInlineButton]] | None, dict[str, Any]]:
    builder = shared_builder()
    total_candidates = len(candidates)
    pages = builder.paginate(candidates, settings.page_size)
    total_pages = max(1, len(pages)) if total_candidates else 1
    total_pages = min(total_pages, settings.max_pages)
    page = max(1, min(page, total_pages))
    start = (page - 1) * settings.page_size
    page_candidates = pages[page - 1] if pages else []

    lines = [f"Candidate Triage (page {page}/{total_pages})"]
    if not page_candidates:
        lines.append("No candidates awaiting triage.")
    else:
        for idx, candidate in enumerate(page_candidates, start=start + 1):
            title, summary, severity = _candidate_display_fields(candidate)
            site_label = candidate.site_id or "unspecified"
            lines.append(f"{idx}. [{severity}] {title} (site {site_label})")
            if summary:
                lines.append(f"Summary: {summary}")
            lines.append(f"Candidate ID: {candidate.candidate_id}")
            attachment_count = _candidate_attachment_count(candidate)
            if attachment_count:
                label = "attachment" if attachment_count == 1 else "attachments"
                lines.append(f"📎 {attachment_count} {label}")
    if total_candidates > settings.page_size * settings.max_pages:
        lines.append("More candidates available. Refine filters in the dashboard.")
        view_more = builder.view_more_line()
        if view_more:
            lines.append(view_more)

    buttons: list[list[TelegramInlineButton]] = []
    for candidate in page_candidates:
        buttons.extend(build_triage_action_buttons(candidate.candidate_id))
    pagination = build_triage_pagination_buttons(page, total_pages)
    if pagination:
        buttons.append(pagination)
    reply_markup = buttons or None
    page_info = {
        "page": page,
        "total_pages": total_pages,
        "total_candidates": total_candidates,
    }
    return "\n".join(lines), reply_markup, page_info


def build_triage_action_buttons(candidate_id: str) -> list[list[TelegramInlineButton]]:
    return [
        [
            TelegramInlineButton(
                text="Accept",
                callback_data=f"{TRIAGE_ACCEPT_ACTION}:{candidate_id}",
            ),
            TelegramInlineButton(
                text="Merge",
                callback_data=f"{TRIAGE_MERGE_ACTION}:{candidate_id}",
            ),
            TelegramInlineButton(
                text="Dismiss",
                callback_data=f"{TRIAGE_DISMISS_ACTION}:{candidate_id}",
            ),
        ]
    ]


def build_dismiss_reason_buttons(candidate_id: str) -> list[list[TelegramInlineButton]]:
    buttons: list[list[TelegramInlineButton]] = []
    row: list[TelegramInlineButton] = []
    for code, label in DISMISS_REASON_CODES:
        row.append(
            TelegramInlineButton(
                text=label,
                callback_data=f"{TRIAGE_DISMISS_REASON_ACTION}:{candidate_id}:{code}",
            )
        )
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    return buttons


def build_triage_pagination_buttons(page: int, total_pages: int) -> list[TelegramInlineButton]:
    buttons: list[TelegramInlineButton] = []
    if total_pages <= 1:
        return buttons
    if page > 1:
        buttons.append(
            TelegramInlineButton(
                text="Prev",
                callback_data=f"{TRIAGE_PAGE_ACTION}:{page - 1}",
            )
        )
    if page < total_pages:
        buttons.append(
            TelegramInlineButton(
                text="Next",
                callback_data=f"{TRIAGE_PAGE_ACTION}:{page + 1}",
            )
        )
    return buttons


def _candidate_display_fields(candidate: Candidate) -> tuple[str, str, str]:
    payload = candidate.candidate_task_json
    title = str(payload.get("title") or "Candidate requires review")
    summary = str(payload.get("summary") or "").strip()
    severity = str(payload.get("suggested_severity") or "P2")
    return title, summary, severity


def _candidate_attachment_count(candidate: Candidate) -> int:
    payload = candidate.candidate_task_json
    attachment_gcs_uris = payload.get("attachment_gcs_uris")
    if isinstance(attachment_gcs_uris, list):
        return len([item for item in attachment_gcs_uris if item])
    bundle = payload.get("evidence_bundle")
    if isinstance(bundle, dict):
        links = bundle.get("evidence_links")
        if isinstance(links, list):
            return len([item for item in links if isinstance(item, dict)])
    return 0


def _merge_candidate_evidence(task: Task, candidate: Candidate) -> Task:
    metadata = dict(task.metadata)
    merged_ids = list(metadata.get("merged_candidate_ids") or [])
    if candidate.candidate_id not in merged_ids:
        merged_ids.append(candidate.candidate_id)
    metadata["merged_candidate_ids"] = merged_ids

    evidence_links = _extract_candidate_evidence_links(candidate)
    existing_links = list(metadata.get("evidence_links") or [])
    if evidence_links:
        merged_links = list(dict.fromkeys(existing_links + evidence_links))
        metadata["evidence_links"] = merged_links

    bundle = metadata.get("evidence_bundle")
    candidate_bundle = _extract_candidate_evidence_bundle(candidate)
    merged_bundle = _merge_evidence_bundles(bundle, candidate_bundle)
    if merged_bundle:
        metadata["evidence_bundle"] = merged_bundle

    attachment_gcs_uris = _extract_candidate_attachment_gcs_uris(candidate)
    existing_attachments = list(metadata.get("attachment_gcs_uris") or [])
    if attachment_gcs_uris:
        merged_attachments = list(dict.fromkeys(existing_attachments + attachment_gcs_uris))
        metadata["attachment_gcs_uris"] = merged_attachments

    return Task(
        tenant_id=task.tenant_id,
        task_id=task.task_id,
        site_id=task.site_id,
        title=task.title,
        summary=task.summary,
        severity=task.severity,
        status=task.status,
        assigned_role=task.assigned_role,
        assigned_to_provider_user_id=task.assigned_to_provider_user_id,
        created_at=task.created_at,
        due_date=task.due_date,
        due_time_local=task.due_time_local,
        source_type=task.source_type,
        source_record_id=task.source_record_id,
        source_draft_id=task.source_draft_id,
        metadata=metadata,
    )


def _extract_candidate_evidence_links(candidate: Candidate) -> list[str]:
    payload = candidate.candidate_task_json
    cleaned: list[str] = []
    raw = payload.get("evidence_links")
    if isinstance(raw, list):
        for item in raw:
            if item is None:
                continue
            value = str(item).strip()
            if value:
                cleaned.append(value)
    bundle = payload.get("evidence_bundle")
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


def _extract_candidate_attachment_gcs_uris(candidate: Candidate) -> list[str]:
    payload = candidate.candidate_task_json
    raw = payload.get("attachment_gcs_uris")
    if isinstance(raw, list):
        cleaned = [str(item).strip() for item in raw if item]
        return [uri for uri in cleaned if uri]
    bundle = payload.get("evidence_bundle")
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


def _extract_candidate_evidence_bundle(candidate: Candidate) -> dict[str, Any] | None:
    payload = candidate.candidate_task_json
    bundle = payload.get("evidence_bundle")
    if isinstance(bundle, dict) and bundle:
        return dict(bundle)
    return None


def _merge_evidence_bundles(
    existing: Any,
    incoming: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if not existing and not incoming:
        return None
    existing_bundle = existing if isinstance(existing, dict) else {}
    incoming_bundle = incoming if isinstance(incoming, dict) else {}
    existing_links = existing_bundle.get("evidence_links")
    incoming_links = incoming_bundle.get("evidence_links")
    merged_links: list[dict[str, Any]] = []
    for link in existing_links or []:
        if isinstance(link, dict):
            merged_links.append(dict(link))
    for link in incoming_links or []:
        if isinstance(link, dict):
            merged_links.append(dict(link))
    deduped_links: list[dict[str, Any]] = []
    seen = set()
    for link in merged_links:
        key = (link.get("type"), link.get("uri"))
        if key in seen:
            continue
        seen.add(key)
        deduped_links.append(link)
    merged_bundle = dict(existing_bundle)
    if incoming_bundle:
        merged_bundle.update({k: v for k, v in incoming_bundle.items() if k != "evidence_links"})
    if deduped_links:
        merged_bundle["evidence_links"] = deduped_links
    source_ids = list(existing_bundle.get("source_record_ids") or [])
    for source_id in incoming_bundle.get("source_record_ids") or []:
        if source_id not in source_ids:
            source_ids.append(source_id)
    if source_ids:
        merged_bundle["source_record_ids"] = source_ids
    return merged_bundle


def _mark_candidate(
    candidate: Candidate,
    *,
    status: str,
    resolved_task_id: str | None,
    dismissed_reason: str | None,
) -> Candidate:
    return Candidate(
        tenant_id=candidate.tenant_id,
        candidate_id=candidate.candidate_id,
        site_id=candidate.site_id,
        created_by_provider=candidate.created_by_provider,
        created_by_provider_user_id=candidate.created_by_provider_user_id,
        source_type=candidate.source_type,
        source_record_id=candidate.source_record_id,
        candidate_task_json=candidate.candidate_task_json,
        status=status,
        created_at=candidate.created_at,
        updated_at=datetime.now(timezone.utc),
        resolved_task_id=resolved_task_id,
        dismissed_reason=dismissed_reason,
        metadata=dict(candidate.metadata),
    )


def _binding_has_role(binding: UserBinding, required_role: str) -> bool:
    required = normalize_role(required_role)
    return any(normalize_role(role) == required for role in binding.roles)


def _is_triage_command(text: str) -> bool:
    cleaned = text.strip().split()
    if not cleaned:
        return False
    command = cleaned[0].split("@", 1)[0].lower()
    return command == "/triage"


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _candidate_sort_key(candidate: Candidate) -> tuple:
    severity_rank = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}.get(
        str(candidate.candidate_task_json.get("suggested_severity") or "P2"),
        4,
    )
    return (candidate.created_at, severity_rank)


def _default_site(binding: UserBinding) -> str | None:
    if len(binding.site_ids) == 1:
        return binding.site_ids[0]
    return None


def _parse_task_id(text: str) -> str | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    if ":" in cleaned:
        parts = cleaned.split(":")
        candidate = parts[-1].strip()
        if candidate:
            return candidate.split()[0]
    return cleaned.split()[0]
