from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class OrgMemoryFeedbackRecord:
    tenant_id: str
    feedback_id: str
    answer_id: str
    query_id: str | None
    created_at: datetime
    user_id: str
    channel: str
    feedback_type: str
    is_helpful: bool | None
    feedback_text: str | None
    metadata: dict[str, Any] = field(default_factory=dict)


class OrgMemoryFeedbackStore:
    def record(self, record: OrgMemoryFeedbackRecord) -> None:
        raise NotImplementedError

    def list_all(self) -> list[OrgMemoryFeedbackRecord]:
        raise NotImplementedError


class InMemoryOrgMemoryFeedbackStore(OrgMemoryFeedbackStore):
    def __init__(self) -> None:
        self._records: list[OrgMemoryFeedbackRecord] = []

    def record(self, record: OrgMemoryFeedbackRecord) -> None:
        self._records.append(record)

    def list_all(self) -> list[OrgMemoryFeedbackRecord]:
        return list(self._records)
