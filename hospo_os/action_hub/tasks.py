from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from hospo_os.action_hub.task_drafts import TaskDraft


@dataclass(frozen=True)
class Task:
    tenant_id: str
    task_id: str
    site_id: str | None
    title: str
    summary: str
    severity: str
    status: str
    assigned_role: str | None
    assigned_to_provider_user_id: str | None
    created_at: datetime
    due_date: str | None
    due_time_local: str | None
    source_type: str
    source_record_id: str
    source_draft_id: str | None
    metadata: dict[str, Any]


@dataclass(frozen=True)
class TaskMeta:
    tenant_id: str
    task_id: str
    bucket: str | None
    source_type: str
    routing_reason: str
    ack_required: bool
    ack_due_at: datetime | None
    ack_status: str
    escalation_level: int
    last_escalated_at: datetime | None
    repeat_signature: str | None
    updated_at: datetime


class TaskStore:
    def create(self, task: Task) -> Task:
        raise NotImplementedError

    def get(self, tenant_id: str, task_id: str) -> Task | None:
        raise NotImplementedError

    def update(self, task: Task) -> Task:
        raise NotImplementedError

    def find_by_draft(self, tenant_id: str, draft_id: str) -> Task | None:
        raise NotImplementedError

    def list_all(self) -> list[Task]:
        raise NotImplementedError


class TaskMetaStore:
    def upsert(self, meta: TaskMeta) -> TaskMeta:
        raise NotImplementedError

    def get(self, tenant_id: str, task_id: str) -> TaskMeta | None:
        raise NotImplementedError

    def list_all(self) -> list[TaskMeta]:
        raise NotImplementedError


class InMemoryTaskStore(TaskStore):
    def __init__(self) -> None:
        self._tasks: dict[tuple[str, str], Task] = {}
        self._draft_index: dict[tuple[str, str], str] = {}

    def create(self, task: Task) -> Task:
        self._tasks[(task.tenant_id, task.task_id)] = task
        if task.source_draft_id:
            self._draft_index[(task.tenant_id, task.source_draft_id)] = task.task_id
        return task

    def get(self, tenant_id: str, task_id: str) -> Task | None:
        return self._tasks.get((tenant_id, task_id))

    def update(self, task: Task) -> Task:
        self._tasks[(task.tenant_id, task.task_id)] = task
        if task.source_draft_id:
            self._draft_index[(task.tenant_id, task.source_draft_id)] = task.task_id
        return task

    def find_by_draft(self, tenant_id: str, draft_id: str) -> Task | None:
        task_id = self._draft_index.get((tenant_id, draft_id))
        if not task_id:
            return None
        return self._tasks.get((tenant_id, task_id))

    def list_all(self) -> list[Task]:
        return list(self._tasks.values())


class InMemoryTaskMetaStore(TaskMetaStore):
    def __init__(self) -> None:
        self._meta: dict[tuple[str, str], TaskMeta] = {}

    def upsert(self, meta: TaskMeta) -> TaskMeta:
        self._meta[(meta.tenant_id, meta.task_id)] = meta
        return meta

    def get(self, tenant_id: str, task_id: str) -> TaskMeta | None:
        return self._meta.get((tenant_id, task_id))

    def list_all(self) -> list[TaskMeta]:
        return list(self._meta.values())


def build_task_from_draft(
    draft: TaskDraft,
    *,
    assigned_to_provider_user_id: str | None,
    status: str = "open",
) -> Task:
    payload = draft.draft_task_json
    title = str(payload.get("title") or "Task requires review")
    summary = str(payload.get("summary") or "").strip()
    severity = str(payload.get("suggested_severity") or "P2")
    due_date = payload.get("suggested_due_date")
    due_time_local = payload.get("suggested_due_time_local")
    assigned_role = payload.get("suggested_assigned_role")
    metadata: dict[str, Any] = {
        "confidence": payload.get("confidence"),
        "requires_operator_edit": payload.get("requires_operator_edit"),
        "source": payload.get("source"),
    }
    evidence_links = payload.get("evidence_links")
    if isinstance(evidence_links, list):
        cleaned = [str(item).strip() for item in evidence_links if item]
        if cleaned:
            metadata["evidence_links"] = cleaned
    attachment_gcs_uris = payload.get("attachment_gcs_uris")
    if isinstance(attachment_gcs_uris, list):
        cleaned = [str(item).strip() for item in attachment_gcs_uris if item]
        if cleaned:
            metadata["attachment_gcs_uris"] = cleaned
    evidence_bundle = payload.get("evidence_bundle")
    if isinstance(evidence_bundle, dict) and evidence_bundle:
        metadata["evidence_bundle"] = dict(evidence_bundle)
    evidence_excerpt = payload.get("evidence_excerpt")
    if isinstance(evidence_excerpt, str) and evidence_excerpt:
        metadata["evidence_excerpt"] = evidence_excerpt
    now = datetime.now(timezone.utc)
    return Task(
        tenant_id=draft.tenant_id,
        task_id=str(uuid4()),
        site_id=draft.site_id,
        title=title,
        summary=summary,
        severity=severity,
        status=status,
        assigned_role=assigned_role,
        assigned_to_provider_user_id=assigned_to_provider_user_id,
        created_at=now,
        due_date=due_date if isinstance(due_date, str) else None,
        due_time_local=due_time_local if isinstance(due_time_local, str) else None,
        source_type=draft.source_type,
        source_record_id=draft.source_record_id,
        source_draft_id=draft.draft_id,
        metadata=metadata,
    )


def build_task_meta_from_draft(
    draft: TaskDraft,
    *,
    task_id: str,
    routing_reason: str,
) -> TaskMeta:
    payload = draft.draft_task_json
    bucket = payload.get("bucket_id")
    ack_required = False
    ack_status = "not_required"
    now = datetime.now(timezone.utc)
    return TaskMeta(
        tenant_id=draft.tenant_id,
        task_id=task_id,
        bucket=bucket if isinstance(bucket, str) else None,
        source_type=draft.source_type,
        routing_reason=routing_reason,
        ack_required=ack_required,
        ack_due_at=None,
        ack_status=ack_status,
        escalation_level=0,
        last_escalated_at=None,
        repeat_signature=draft.draft_id,
        updated_at=now,
    )
