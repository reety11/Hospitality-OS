from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import uuid4

from hospo_os.action_hub.tasks import Task, TaskMeta


@dataclass(frozen=True)
class Candidate:
    tenant_id: str
    candidate_id: str
    site_id: str | None
    created_by_provider: str | None
    created_by_provider_user_id: str | None
    source_type: str
    source_record_id: str
    candidate_task_json: Mapping[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime
    resolved_task_id: str | None = None
    dismissed_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class CandidateStore:
    def create(self, candidate: Candidate) -> Candidate:
        raise NotImplementedError

    def get(self, tenant_id: str, candidate_id: str) -> Candidate | None:
        raise NotImplementedError

    def update(self, candidate: Candidate) -> Candidate:
        raise NotImplementedError

    def find_by_source(
        self,
        tenant_id: str,
        source_type: str,
        source_record_id: str,
    ) -> Candidate | None:
        raise NotImplementedError

    def list_all(self) -> list[Candidate]:
        raise NotImplementedError


class InMemoryCandidateStore(CandidateStore):
    def __init__(self) -> None:
        self._candidates: dict[tuple[str, str], Candidate] = {}
        self._source_index: dict[tuple[str, str, str], str] = {}

    def create(self, candidate: Candidate) -> Candidate:
        self._candidates[(candidate.tenant_id, candidate.candidate_id)] = candidate
        self._source_index[
            (candidate.tenant_id, candidate.source_type, candidate.source_record_id)
        ] = candidate.candidate_id
        return candidate

    def get(self, tenant_id: str, candidate_id: str) -> Candidate | None:
        return self._candidates.get((tenant_id, candidate_id))

    def update(self, candidate: Candidate) -> Candidate:
        self._candidates[(candidate.tenant_id, candidate.candidate_id)] = candidate
        self._source_index[
            (candidate.tenant_id, candidate.source_type, candidate.source_record_id)
        ] = candidate.candidate_id
        return candidate

    def find_by_source(
        self,
        tenant_id: str,
        source_type: str,
        source_record_id: str,
    ) -> Candidate | None:
        candidate_id = self._source_index.get((tenant_id, source_type, source_record_id))
        if not candidate_id:
            return None
        return self._candidates.get((tenant_id, candidate_id))

    def list_all(self) -> list[Candidate]:
        return list(self._candidates.values())


def new_candidate_id() -> str:
    return str(uuid4())


def build_task_from_candidate(
    candidate: Candidate,
    *,
    assigned_to_provider_user_id: str | None,
    status: str = "open",
) -> Task:
    payload = candidate.candidate_task_json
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
        "candidate_id": candidate.candidate_id,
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
    if candidate.metadata:
        metadata["candidate_metadata"] = dict(candidate.metadata)
    now = datetime.now(timezone.utc)
    return Task(
        tenant_id=candidate.tenant_id,
        task_id=str(uuid4()),
        site_id=candidate.site_id,
        title=title,
        summary=summary,
        severity=severity,
        status=status,
        assigned_role=assigned_role if isinstance(assigned_role, str) else None,
        assigned_to_provider_user_id=assigned_to_provider_user_id,
        created_at=now,
        due_date=due_date if isinstance(due_date, str) else None,
        due_time_local=due_time_local if isinstance(due_time_local, str) else None,
        source_type=candidate.source_type,
        source_record_id=candidate.source_record_id,
        source_draft_id=None,
        metadata=metadata,
    )


def build_task_meta_from_candidate(
    candidate: Candidate,
    *,
    task_id: str,
    routing_reason: str,
) -> TaskMeta:
    payload = candidate.candidate_task_json
    bucket = payload.get("bucket_id")
    ack_required = False
    ack_status = "not_required"
    now = datetime.now(timezone.utc)
    return TaskMeta(
        tenant_id=candidate.tenant_id,
        task_id=task_id,
        bucket=bucket if isinstance(bucket, str) else None,
        source_type=candidate.source_type,
        routing_reason=routing_reason,
        ack_required=ack_required,
        ack_due_at=None,
        ack_status=ack_status,
        escalation_level=0,
        last_escalated_at=None,
        repeat_signature=candidate.candidate_id,
        updated_at=now,
    )
