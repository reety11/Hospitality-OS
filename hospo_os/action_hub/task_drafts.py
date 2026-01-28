from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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
