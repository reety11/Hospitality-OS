from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from statistics import median
from typing import Any, Mapping

from hospo_os.action_hub.candidates import CandidateStore
from hospo_os.action_hub.monitoring import scan_monitoring_alerts
from hospo_os.action_hub.task_drafts import TaskDraftStore
from hospo_os.action_hub.tasks import TaskStore
from hospo_os.action_hub.telegram_tasks import OPEN_STATUSES
from hospo_os.action_hub.telegram_triage import PENDING_TRIAGE_STATUSES
from hospo_os.audit_log import AuditLogStore
from hospo_os.auth.rbac import normalize_role


@dataclass
class GroupAccumulator:
    site_id: str | None
    role: str | None
    task_total: int = 0
    task_completed: int = 0
    completion_hours: list[float] = field(default_factory=list)
    overdue_count: int = 0
    candidate_backlog: int = 0
    drafts_total: int = 0
    drafts_confirmed: int = 0
    candidate_cap_hit_count: int = 0
    group_ack_total: int = 0
    group_ack_enabled: int = 0


@dataclass(frozen=True)
class ActionHubMetricsService:
    task_store: TaskStore | None
    candidate_store: CandidateStore | None
    draft_store: TaskDraftStore | None
    audit_log: AuditLogStore | None

    def collect(self, *, tenant_id: str, site_id: str | None = None) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        groups: dict[tuple[str | None, str | None], GroupAccumulator] = {}

        def ensure_group(key: tuple[str | None, str | None]) -> GroupAccumulator:
            if key not in groups:
                groups[key] = GroupAccumulator(site_id=key[0], role=key[1])
            return groups[key]

        tasks = []
        if self.task_store is not None:
            for task in self.task_store.list_all():
                if task.tenant_id != tenant_id:
                    continue
                if site_id is not None and task.site_id != site_id:
                    continue
                tasks.append(task)

        for task in tasks:
            role = _normalize_role(task.assigned_role)
            group = ensure_group((task.site_id, role))
            group.task_total += 1
            if task.status == "completed":
                group.task_completed += 1
                completed_at = _task_completed_at(task)
                if completed_at:
                    duration_hours = (completed_at - task.created_at).total_seconds() / 3600
                    if duration_hours >= 0:
                        group.completion_hours.append(duration_hours)
            if task.status in OPEN_STATUSES and _is_overdue(task, now):
                group.overdue_count += 1

        if self.candidate_store is not None:
            for candidate in self.candidate_store.list_all():
                if candidate.tenant_id != tenant_id:
                    continue
                if site_id is not None and candidate.site_id != site_id:
                    continue
                role = _normalize_role(_role_from_payload(candidate.candidate_task_json))
                group = ensure_group((candidate.site_id, role))
                if candidate.status in PENDING_TRIAGE_STATUSES:
                    group.candidate_backlog += 1
                if _is_candidate_cap_hit(candidate):
                    group.candidate_cap_hit_count += 1

        drafts_by_id: dict[str, tuple[str | None, str | None]] = {}
        if self.draft_store is not None:
            for draft in self.draft_store.list_all():
                if draft.tenant_id != tenant_id:
                    continue
                if site_id is not None and draft.site_id != site_id:
                    continue
                role = _normalize_role(_role_from_payload(draft.draft_task_json))
                key = (draft.site_id, role)
                drafts_by_id[draft.draft_id] = key
                group = ensure_group(key)
                group.drafts_total += 1
                if draft.status == "confirmed":
                    group.drafts_confirmed += 1

        if self.audit_log is not None:
            for entry in self.audit_log.list_all():
                if entry.tenant_id != tenant_id:
                    continue
                if entry.action != "draft_confirmation_sent":
                    continue
                if not isinstance(entry.payload, Mapping):
                    continue
                draft_id = entry.payload.get("draft_id")
                if isinstance(draft_id, str) and draft_id in drafts_by_id:
                    key = drafts_by_id[draft_id]
                else:
                    key = (entry.site_id, None)
                if site_id is not None and key[0] != site_id:
                    continue
                group = ensure_group(key)
                group.group_ack_total += 1
                if entry.payload.get("group_ack_message_id"):
                    group.group_ack_enabled += 1

        result_groups = []
        for group in groups.values():
            completion_rate = _safe_rate(group.task_completed, group.task_total)
            draft_rate = _safe_rate(group.drafts_confirmed, group.drafts_total)
            ack_rate = _safe_rate(group.group_ack_enabled, group.group_ack_total)
            median_hours = median(group.completion_hours) if group.completion_hours else None
            result_groups.append(
                {
                    "site_id": group.site_id,
                    "role": group.role,
                    "task_completion_rate": completion_rate,
                    "median_time_to_complete_hours": median_hours,
                    "overdue_count": group.overdue_count,
                    "candidate_backlog": group.candidate_backlog,
                    "drafts_created": group.drafts_total,
                    "drafts_confirmed_rate": draft_rate,
                    "candidate_cap_hit_count": group.candidate_cap_hit_count,
                    "group_ack_enabled_rate": ack_rate,
                }
            )

        alerts = scan_monitoring_alerts(
            audit_log=self.audit_log,
            tenant_id=tenant_id,
            site_id=site_id,
            now=now,
        )

        return {
            "generated_at": now.isoformat(),
            "groups": sorted(
                result_groups,
                key=lambda item: (item["site_id"] or "", item["role"] or ""),
            ),
            "monitoring_alerts": [alert.as_dict() for alert in alerts],
        }


@dataclass(frozen=True)
class ActionHubMetricsSources:
    task_store: TaskStore | None
    candidate_store: CandidateStore | None
    draft_store: TaskDraftStore | None
    audit_log: AuditLogStore | None


def build_action_hub_metrics_service(
    *, sources: ActionHubMetricsSources
) -> ActionHubMetricsService:
    return ActionHubMetricsService(
        task_store=sources.task_store,
        candidate_store=sources.candidate_store,
        draft_store=sources.draft_store,
        audit_log=sources.audit_log,
    )


def _normalize_role(role: str | None) -> str | None:
    if not role:
        return None
    return normalize_role(role)


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return numerator / denominator


def _role_from_payload(payload: Mapping[str, Any]) -> str | None:
    role = payload.get("suggested_assigned_role") if isinstance(payload, Mapping) else None
    if isinstance(role, str) and role.strip():
        return role
    return None


def _task_completed_at(task: Any) -> datetime | None:
    metadata = getattr(task, "metadata", {}) or {}
    updated_at = metadata.get("status_updated_at")
    if isinstance(updated_at, str):
        parsed = _parse_datetime(updated_at)
        if parsed:
            return parsed
    updates = metadata.get("updates")
    if isinstance(updates, list):
        for update in reversed(updates):
            if not isinstance(update, Mapping):
                continue
            if update.get("type") != "status":
                continue
            if update.get("status") != "completed":
                continue
            parsed = _parse_datetime(update.get("created_at"))
            if parsed:
                return parsed
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _is_overdue(task: Any, now: datetime) -> bool:
    due_at = _task_due_at(task)
    if not due_at:
        return False
    return due_at < now


def _task_due_at(task: Any) -> datetime | None:
    due_date = getattr(task, "due_date", None)
    if not isinstance(due_date, str) or not due_date:
        return None
    try:
        parsed_date = date.fromisoformat(due_date)
    except ValueError:
        return None
    due_time = _parse_time(getattr(task, "due_time_local", None))
    return datetime.combine(parsed_date, due_time, tzinfo=timezone.utc)


def _parse_time(value: Any) -> time:
    if isinstance(value, str):
        try:
            parts = value.split(":")
            hours = int(parts[0])
            minutes = int(parts[1]) if len(parts) > 1 else 0
            return time(hour=hours, minute=minutes)
        except (ValueError, IndexError):
            return time(23, 59)
    return time(23, 59)


def _is_candidate_cap_hit(candidate: Any) -> bool:
    metadata = getattr(candidate, "metadata", {}) or {}
    if isinstance(metadata, Mapping):
        if metadata.get("is_overflow") is True:
            return True
    return False
