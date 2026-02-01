from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class OrgMemoryAnswerRecord:
    tenant_id: str
    answer_id: str
    query_id: str | None
    site_id: str | None
    user_id: str
    channel: str
    question_text: str
    answer_text: str | None
    status: str
    evidence_summary: str | None
    evidence_bundle: list[dict[str, Any]] | None
    created_at: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


class OrgMemoryAnswerStore:
    def record(self, record: OrgMemoryAnswerRecord) -> None:
        raise NotImplementedError

    def get(self, tenant_id: str, answer_id: str) -> OrgMemoryAnswerRecord | None:
        raise NotImplementedError

    def list_all(self) -> list[OrgMemoryAnswerRecord]:
        raise NotImplementedError


class InMemoryOrgMemoryAnswerStore(OrgMemoryAnswerStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], OrgMemoryAnswerRecord] = {}

    def record(self, record: OrgMemoryAnswerRecord) -> None:
        self._records[(record.tenant_id, record.answer_id)] = record

    def get(self, tenant_id: str, answer_id: str) -> OrgMemoryAnswerRecord | None:
        return self._records.get((tenant_id, answer_id))

    def list_all(self) -> list[OrgMemoryAnswerRecord]:
        return list(self._records.values())
