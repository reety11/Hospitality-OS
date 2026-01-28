from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from uuid import uuid4


@dataclass(frozen=True)
class TaskDraft:
    tenant_id: str
    draft_id: str
    site_id: str | None
    created_by_provider: str
    created_by_provider_user_id: str | None
    source_type: str
    source_record_id: str
    draft_task_json: Mapping[str, Any]
    status: str
    created_at: datetime
    expires_at: datetime


class TaskDraftStore:
    def create(self, draft: TaskDraft) -> TaskDraft:
        raise NotImplementedError

    def get(self, tenant_id: str, draft_id: str) -> TaskDraft | None:
        raise NotImplementedError

    def find_by_source(
        self, tenant_id: str, source_type: str, source_record_id: str
    ) -> TaskDraft | None:
        raise NotImplementedError

    def update(self, draft: TaskDraft) -> TaskDraft:
        raise NotImplementedError

    def list_all(self) -> list[TaskDraft]:
        raise NotImplementedError


class InMemoryTaskDraftStore(TaskDraftStore):
    def __init__(self) -> None:
        self._drafts: dict[tuple[str, str], TaskDraft] = {}
        self._source_index: dict[tuple[str, str, str], str] = {}

    def create(self, draft: TaskDraft) -> TaskDraft:
        self._drafts[(draft.tenant_id, draft.draft_id)] = draft
        self._source_index[(draft.tenant_id, draft.source_type, draft.source_record_id)] = (
            draft.draft_id
        )
        return draft

    def get(self, tenant_id: str, draft_id: str) -> TaskDraft | None:
        return self._drafts.get((tenant_id, draft_id))

    def find_by_source(
        self, tenant_id: str, source_type: str, source_record_id: str
    ) -> TaskDraft | None:
        key = (tenant_id, source_type, source_record_id)
        draft_id = self._source_index.get(key)
        if not draft_id:
            return None
        return self._drafts.get((tenant_id, draft_id))

    def update(self, draft: TaskDraft) -> TaskDraft:
        self._drafts[(draft.tenant_id, draft.draft_id)] = draft
        self._source_index[(draft.tenant_id, draft.source_type, draft.source_record_id)] = (
            draft.draft_id
        )
        return draft

    def list_all(self) -> list[TaskDraft]:
        return list(self._drafts.values())


def new_draft_id() -> str:
    return str(uuid4())


def build_expires_at(created_at: datetime, expiry_days: int) -> datetime:
    if expiry_days < 0:
        raise ValueError("expiry days must be non-negative")
    return created_at + timedelta(days=expiry_days)


def is_draft_expired(draft: TaskDraft, now: datetime) -> bool:
    if draft.status == "expired":
        return True
    if draft.status != "pending_confirm":
        return False
    return _dt_to_epoch(now) >= _dt_to_epoch(draft.expires_at)


def expire_draft(draft: TaskDraft) -> TaskDraft:
    if draft.status == "expired":
        return draft
    return TaskDraft(
        tenant_id=draft.tenant_id,
        draft_id=draft.draft_id,
        site_id=draft.site_id,
        created_by_provider=draft.created_by_provider,
        created_by_provider_user_id=draft.created_by_provider_user_id,
        source_type=draft.source_type,
        source_record_id=draft.source_record_id,
        draft_task_json=draft.draft_task_json,
        status="expired",
        created_at=draft.created_at,
        expires_at=draft.expires_at,
    )


def _dt_to_epoch(value: datetime) -> float:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).timestamp()
    return value.timestamp()
