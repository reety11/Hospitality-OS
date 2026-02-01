from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
from uuid import uuid4

from hospo_os.action_hub.tasks import Task, TaskStore
from hospo_os.cadence_engine.shift_report_flow import (
    REPORT_STATUS_PARTIAL,
    REPORT_STATUS_SUBMITTED,
    ShiftReportInstance,
    ShiftReportStore,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    REVIEW_STATUS_SUBMITTED,
    WeeklyReviewVersion,
    WeeklyReviewVersionStore,
)
from hospo_os.org_memory.chunking import (
    ChunkingPolicy,
    OrgMemoryChunkRecord,
    OrgMemoryChunkStore,
    build_chunk_id,
    chunk_text,
)
from hospo_os.org_memory.embeddings import (
    EmbeddingSettings,
    OrgMemoryEmbeddingJobRunner,
    OrgMemoryEmbeddingStore,
)

_SOURCE_TYPE_MAP = {
    "shift_reports": "shift_report",
    "weekly_reviews": "weekly_review",
    "tasks": "task",
}


class OrgMemoryOpsIndexClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass(frozen=True)
class OrgMemoryIndexWatermark:
    tenant_id: str
    source_type: str
    source_id: str
    site_id: str | None
    last_indexed_at: datetime
    last_source_updated_at: datetime
    source_record_hash: str
    status: str
    last_run_id: str
    updated_at: datetime


class OrgMemoryIndexWatermarkStore:
    def get(
        self, tenant_id: str, source_type: str, source_id: str
    ) -> OrgMemoryIndexWatermark | None:
        raise NotImplementedError

    def upsert(self, watermark: OrgMemoryIndexWatermark) -> OrgMemoryIndexWatermark:
        raise NotImplementedError

    def list_all(self) -> list[OrgMemoryIndexWatermark]:
        raise NotImplementedError


class InMemoryOrgMemoryIndexWatermarkStore(OrgMemoryIndexWatermarkStore):
    def __init__(self) -> None:
        self._watermarks: dict[tuple[str, str, str], OrgMemoryIndexWatermark] = {}

    def get(
        self, tenant_id: str, source_type: str, source_id: str
    ) -> OrgMemoryIndexWatermark | None:
        return self._watermarks.get((tenant_id, source_type, source_id))

    def upsert(self, watermark: OrgMemoryIndexWatermark) -> OrgMemoryIndexWatermark:
        self._watermarks[(watermark.tenant_id, watermark.source_type, watermark.source_id)] = (
            watermark
        )
        return watermark

    def list_all(self) -> list[OrgMemoryIndexWatermark]:
        return list(self._watermarks.values())


@dataclass(frozen=True)
class OrgMemoryOpsIndexResult:
    run_id: str
    total_records: int
    indexed_records: int
    skipped_records: int
    total_chunks: int
    embedded_chunks: int
    cap_stop_reason: str | None
    hard_stop_engaged: bool
    started_at: datetime
    ended_at: datetime


@dataclass(frozen=True)
class _OpsRecord:
    tenant_id: str
    source_type: str
    source_id: str
    site_id: str | None
    occurred_at: datetime | None
    updated_at: datetime
    text: str
    doc_id: str
    doc_version: int = 1


class OrgMemoryOpsIndexer:
    def __init__(
        self,
        *,
        shift_report_store: ShiftReportStore | None,
        weekly_review_store: WeeklyReviewVersionStore | None,
        task_store: TaskStore | None,
        chunk_store: OrgMemoryChunkStore,
        embedding_runner: OrgMemoryEmbeddingJobRunner,
        embedding_store: OrgMemoryEmbeddingStore,
        watermark_store: OrgMemoryIndexWatermarkStore,
        clock: OrgMemoryOpsIndexClock | None = None,
    ) -> None:
        self._shift_report_store = shift_report_store
        self._weekly_review_store = weekly_review_store
        self._task_store = task_store
        self._chunk_store = chunk_store
        self._embedding_runner = embedding_runner
        self._embedding_store = embedding_store
        self._watermark_store = watermark_store
        self._clock = clock or OrgMemoryOpsIndexClock()

    def run(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        config: Mapping[str, object],
        now: datetime | None = None,
    ) -> OrgMemoryOpsIndexResult:
        run_id = uuid4().hex
        started_at = now or self._clock.now()
        enabled_sources = _enabled_source_types(config)
        records: list[_OpsRecord] = []
        if "shift_report" in enabled_sources and self._shift_report_store:
            records.extend(
                _shift_report_records(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    store=self._shift_report_store,
                )
            )
        if "weekly_review" in enabled_sources and self._weekly_review_store:
            records.extend(
                _weekly_review_records(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    store=self._weekly_review_store,
                )
            )
        if "task" in enabled_sources and self._task_store:
            records.extend(
                _task_records(tenant_id=tenant_id, site_id=site_id, store=self._task_store)
            )

        indexed_records = 0
        skipped_records = 0
        total_chunks = 0
        record_chunks: dict[tuple[str, str], list[OrgMemoryChunkRecord]] = {}
        chunks_for_embedding: list[OrgMemoryChunkRecord] = []
        policy = ChunkingPolicy.from_config(config)
        for record in records:
            if not record.text.strip():
                skipped_records += 1
                self._watermark_store.upsert(
                    _build_watermark(
                        record=record,
                        run_id=run_id,
                        status="empty",
                        record_hash=_hash_text(record.text),
                        indexed_at=started_at,
                    )
                )
                continue
            record_hash = _hash_text(record.text)
            watermark = self._watermark_store.get(tenant_id, record.source_type, record.source_id)
            if (
                watermark
                and watermark.status == "indexed"
                and watermark.source_record_hash == record_hash
            ):
                skipped_records += 1
                continue
            try:
                chunks = _build_chunks(record=record, policy=policy, created_at=started_at)
            except Exception:
                skipped_records += 1
                self._watermark_store.upsert(
                    _build_watermark(
                        record=record,
                        run_id=run_id,
                        status="chunking_failed",
                        record_hash=record_hash,
                        indexed_at=started_at,
                    )
                )
                continue
            record_chunks[(record.source_type, record.source_id)] = chunks
            total_chunks += len(chunks)
            indexed_records += 1
            for chunk in chunks:
                if self._chunk_store.get(chunk.tenant_id, chunk.chunk_id) is None:
                    self._chunk_store.add(chunk)
            chunks_for_embedding.extend(chunks)

        embedded_chunks = 0
        cap_stop_reason: str | None = None
        hard_stop_engaged = False
        if chunks_for_embedding:
            result = self._embedding_runner.run(
                chunks=chunks_for_embedding,
                tenant_id=tenant_id,
                site_id=site_id,
                config=config,
                now=started_at,
            )
            embedded_chunks = result.success_count
            cap_stop_reason = result.cap_stop_reason
            hard_stop_engaged = result.hard_stop_engaged

        settings = EmbeddingSettings.from_config(config)
        embedding_status = _build_embedding_status(
            self._embedding_store.list_by_tenant(tenant_id, model=settings.model)
        )
        for record in records:
            key = (record.source_type, record.source_id)
            chunks = record_chunks.get(key)
            if not chunks:
                continue
            all_ready = all(embedding_status.get(chunk.chunk_id) == "ready" for chunk in chunks)
            status = "indexed" if all_ready else "partial"
            self._watermark_store.upsert(
                _build_watermark(
                    record=record,
                    run_id=run_id,
                    status=status,
                    record_hash=_hash_text(record.text),
                    indexed_at=started_at,
                )
            )

        ended_at = self._clock.now()
        return OrgMemoryOpsIndexResult(
            run_id=run_id,
            total_records=len(records),
            indexed_records=indexed_records,
            skipped_records=skipped_records,
            total_chunks=total_chunks,
            embedded_chunks=embedded_chunks,
            cap_stop_reason=cap_stop_reason,
            hard_stop_engaged=hard_stop_engaged,
            started_at=started_at,
            ended_at=ended_at,
        )


def _enabled_source_types(config: Mapping[str, object]) -> set[str]:
    sources = config.get("sources", {})
    if not isinstance(sources, Mapping):
        return set()
    enabled: set[str] = set()
    for key, value in sources.items():
        if not value:
            continue
        mapped = _SOURCE_TYPE_MAP.get(str(key))
        if mapped:
            enabled.add(mapped)
    return enabled


def _shift_report_records(
    *,
    tenant_id: str,
    site_id: str | None,
    store: ShiftReportStore,
) -> list[_OpsRecord]:
    records: list[_OpsRecord] = []
    for report in store.list_all():
        if report.tenant_id != tenant_id:
            continue
        if site_id and report.site_id != site_id:
            continue
        if report.status not in {REPORT_STATUS_SUBMITTED, REPORT_STATUS_PARTIAL}:
            continue
        text = _shift_report_text(report)
        updated_at = report.submitted_at or report.created_at
        records.append(
            _OpsRecord(
                tenant_id=tenant_id,
                source_type="shift_report",
                source_id=report.shift_report_id,
                site_id=report.site_id,
                occurred_at=report.submitted_at or report.created_at,
                updated_at=updated_at,
                text=text,
                doc_id=f"shift_report:{report.shift_report_id}",
            )
        )
    return records


def _weekly_review_records(
    *,
    tenant_id: str,
    site_id: str | None,
    store: WeeklyReviewVersionStore,
) -> list[_OpsRecord]:
    records: list[_OpsRecord] = []
    for version in store.list_all():
        if version.tenant_id != tenant_id:
            continue
        if site_id and version.site_id != site_id:
            continue
        if version.status != REVIEW_STATUS_SUBMITTED:
            continue
        text = _weekly_review_text(version)
        records.append(
            _OpsRecord(
                tenant_id=tenant_id,
                source_type="weekly_review",
                source_id=version.weekly_review_version_id,
                site_id=version.site_id,
                occurred_at=version.submitted_at,
                updated_at=version.submitted_at,
                text=text,
                doc_id=f"weekly_review:{version.weekly_review_version_id}",
            )
        )
    return records


def _task_records(
    *,
    tenant_id: str,
    site_id: str | None,
    store: TaskStore,
) -> list[_OpsRecord]:
    records: list[_OpsRecord] = []
    for task in store.list_all():
        if task.tenant_id != tenant_id:
            continue
        if site_id and task.site_id != site_id:
            continue
        updated_at = _task_updated_at(task)
        records.append(
            _OpsRecord(
                tenant_id=tenant_id,
                source_type="task",
                source_id=task.task_id,
                site_id=task.site_id,
                occurred_at=updated_at,
                updated_at=updated_at,
                text=_task_text(task),
                doc_id=f"task:{task.task_id}",
            )
        )
    return records


def _shift_report_text(report: ShiftReportInstance) -> str:
    lines: list[str] = [
        f"Shift report {report.shift_report_id}",
        f"Site: {report.site_id}",
        f"Service: {report.service_name} on {report.service_date.isoformat()}",
        f"Status: {report.status}",
    ]
    if report.followups_text:
        lines.append(f"Followups: {report.followups_text}")
    module_answers = report.module_answers_json
    if isinstance(module_answers, Mapping):
        if _is_split_module_answers(module_answers):
            for section, answers in sorted(module_answers.items()):
                lines.append(f"Section: {section}")
                _append_module_answers(lines, answers)
        else:
            _append_module_answers(lines, module_answers)
    return "\n".join(lines)


def _is_split_module_answers(module_answers: Mapping[str, Any]) -> bool:
    for key, value in module_answers.items():
        if key in {"foh", "boh", "single"} and isinstance(value, Mapping):
            return True
    return False


def _weekly_review_text(version: WeeklyReviewVersion) -> str:
    lines: list[str] = [
        f"Weekly review {version.weekly_review_version_id}",
        f"Site: {version.site_id}",
        f"Week start: {version.week_start_date.isoformat()}",
        f"Status: {version.status}",
    ]
    if version.followups_text:
        lines.append(f"Followups: {version.followups_text}")
    commentary = version.commentary_json
    if isinstance(commentary, Mapping):
        _append_module_answers(lines, commentary)
    return "\n".join(lines)


def _task_text(task: Task) -> str:
    lines: list[str] = [
        f"Task {task.task_id}",
        f"Title: {task.title}",
        f"Summary: {task.summary}",
        f"Status: {task.status}",
        f"Severity: {task.severity}",
    ]
    if task.assigned_role:
        lines.append(f"Assigned role: {task.assigned_role}")
    if task.due_date:
        lines.append(f"Due date: {task.due_date}")
    if task.due_time_local:
        lines.append(f"Due time: {task.due_time_local}")
    updates = task.metadata.get("updates")
    if isinstance(updates, list) and updates:
        lines.append("Updates:")
        for update in updates:
            if not isinstance(update, Mapping):
                continue
            created_at = update.get("created_at")
            entry = _update_text(update)
            if entry:
                if created_at:
                    lines.append(f"- {created_at}: {entry}")
                else:
                    lines.append(f"- {entry}")
    return "\n".join(lines)


def _update_text(update: Mapping[str, Any]) -> str | None:
    update_type = update.get("type")
    if update_type == "comment":
        text = update.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
    if update_type == "status":
        status = update.get("status")
        if isinstance(status, str) and status.strip():
            return f"Status changed to {status.strip()}"
    return None


def _append_module_answers(lines: list[str], module_answers: Mapping[str, Any]) -> None:
    for module_id in sorted(module_answers.keys()):
        answer = module_answers.get(module_id)
        if not isinstance(answer, Mapping):
            continue
        title = answer.get("title") or module_id
        response_text = answer.get("response_text")
        if isinstance(response_text, str) and response_text.strip():
            lines.append(f"{title}: {response_text.strip()}")
        bullets = answer.get("bullets")
        if isinstance(bullets, list):
            cleaned = [str(item).strip() for item in bullets if str(item).strip()]
            if cleaned:
                lines.append(f"{title} actions: {'; '.join(cleaned)}")


def _task_updated_at(task: Task) -> datetime:
    updated_at = task.created_at
    metadata = task.metadata
    if isinstance(metadata, Mapping):
        status_updated = metadata.get("status_updated_at")
        parsed = _parse_iso_datetime(status_updated)
        if parsed and parsed > updated_at:
            updated_at = parsed
        updates = metadata.get("updates")
        if isinstance(updates, list):
            for update in updates:
                if not isinstance(update, Mapping):
                    continue
                parsed = _parse_iso_datetime(update.get("created_at"))
                if parsed and parsed > updated_at:
                    updated_at = parsed
    return updated_at


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _build_chunks(
    *,
    record: _OpsRecord,
    policy: ChunkingPolicy,
    created_at: datetime,
) -> list[OrgMemoryChunkRecord]:
    parts = chunk_text(
        record.text,
        chunk_size_chars=policy.chunk_size_chars,
        chunk_overlap_chars=policy.chunk_overlap_chars,
        max_chunks_per_doc=policy.max_chunks_per_doc,
    )
    chunks: list[OrgMemoryChunkRecord] = []
    for index, (char_start, char_end, excerpt) in enumerate(parts):
        text_hash = _hash_text(excerpt)
        chunk_id = build_chunk_id(
            tenant_id=record.tenant_id,
            doc_id=record.doc_id,
            doc_version=record.doc_version,
            chunk_index=index,
            char_start=char_start,
            char_end=char_end,
            text_hash=text_hash,
        )
        chunks.append(
            OrgMemoryChunkRecord(
                tenant_id=record.tenant_id,
                chunk_id=chunk_id,
                doc_id=record.doc_id,
                doc_version=record.doc_version,
                source_type=record.source_type,
                source_id=record.source_id,
                site_id=record.site_id,
                occurred_at=record.occurred_at,
                chunk_index=index,
                char_start=char_start,
                char_end=char_end,
                text_excerpt=excerpt,
                text_hash=text_hash,
                language=None,
                tags=None,
                site_scope=None,
                allowed_roles=None,
                created_at=created_at,
            )
        )
    return chunks


def _build_embedding_status(
    embeddings: Iterable[Any],
) -> dict[str, str]:
    status_map: dict[str, str] = {}
    for record in embeddings:
        chunk_id = getattr(record, "chunk_id", None)
        status = getattr(record, "status", None)
        if isinstance(chunk_id, str) and isinstance(status, str):
            status_map[chunk_id] = status
    return status_map


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _build_watermark(
    *,
    record: _OpsRecord,
    run_id: str,
    status: str,
    record_hash: str,
    indexed_at: datetime,
) -> OrgMemoryIndexWatermark:
    return OrgMemoryIndexWatermark(
        tenant_id=record.tenant_id,
        source_type=record.source_type,
        source_id=record.source_id,
        site_id=record.site_id,
        last_indexed_at=indexed_at,
        last_source_updated_at=record.updated_at,
        source_record_hash=record_hash,
        status=status,
        last_run_id=run_id,
        updated_at=indexed_at,
    )
