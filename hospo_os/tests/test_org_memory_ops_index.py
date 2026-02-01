from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.action_hub.tasks import InMemoryTaskStore, Task
from hospo_os.cadence_engine.shift_report_flow import (
    REPORT_STATUS_SUBMITTED,
    InMemoryShiftReportStore,
    ShiftReportInstance,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    REVIEW_STATUS_SUBMITTED,
    InMemoryWeeklyReviewVersionStore,
    WeeklyReviewVersion,
)
from hospo_os.org_memory.chunking import InMemoryOrgMemoryChunkStore
from hospo_os.org_memory.embeddings import (
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingRunStore,
    InMemoryOrgMemoryEmbeddingStore,
    InMemoryOrgMemoryEmbeddingUsageStore,
    OrgMemoryEmbeddingJobRunner,
)
from hospo_os.org_memory.ops_index import (
    InMemoryOrgMemoryIndexWatermarkStore,
    OrgMemoryOpsIndexer,
)


def _config(*, sources: dict[str, bool]) -> dict[str, object]:
    return {
        "sources": {
            "uploaded_docs": False,
            "shift_reports": sources.get("shift_reports", False),
            "weekly_reviews": sources.get("weekly_reviews", False),
            "tasks": sources.get("tasks", False),
            "forecasts": False,
            "finance_docs": False,
        },
        "ingestion": {
            "chunking": {
                "chunk_size_chars": 400,
                "chunk_overlap_chars": 0,
                "max_chunks_per_doc": 10,
            },
            "embedding": {
                "provider": "vertex_ai",
                "model": "text-embedding-004",
                "batch_size": 10,
                "vector_dim": 3,
                "max_qps": 100.0,
            },
        },
        "cost_controls": {
            "embeddings": {
                "max_embeddings_per_day": 100,
                "max_docs_per_day": 50,
                "hard_stop_on_cap": True,
            }
        },
    }


def _shift_report(now: datetime) -> ShiftReportInstance:
    return ShiftReportInstance(
        tenant_id="tenant-1",
        shift_report_id="shift-1",
        site_id="site-1",
        service_date=date(2026, 1, 4),
        service_name="dinner",
        template_mode="single",
        status=REPORT_STATUS_SUBMITTED,
        created_at=now,
        created_by_user_id="user-1",
        submitted_at=now,
        module_answers_json={
            "ops_issues": {
                "title": "Ops issues",
                "response_text": "Fridge leaking near prep.",
            }
        },
        followups_text="Arrange technician.",
        evidence_bundle_json=None,
    )


def _weekly_review(now: datetime) -> WeeklyReviewVersion:
    return WeeklyReviewVersion(
        tenant_id="tenant-1",
        weekly_review_version_id="review-1",
        site_id="site-1",
        week_start_date=date(2026, 1, 1),
        status=REVIEW_STATUS_SUBMITTED,
        created_at=now,
        created_by_user_id="user-2",
        submitted_at=now,
        snapshot_json={},
        commentary_json={"wins": {"title": "Wins", "response_text": "Great service recovery."}},
        followups_text="Review labour scheduling.",
        evidence_bundle_json={},
    )


def _task(now: datetime) -> Task:
    return Task(
        tenant_id="tenant-1",
        task_id="task-1",
        site_id="site-1",
        title="Fix fridge leak",
        summary="Water pooling in walk-in.",
        severity="P2",
        status="open",
        assigned_role="GM",
        assigned_to_provider_user_id=None,
        created_at=now,
        due_date=None,
        due_time_local=None,
        source_type="shift_report",
        source_record_id="shift-1",
        source_draft_id=None,
        metadata={
            "updates": [
                {
                    "type": "comment",
                    "text": "Called technician.",
                    "created_at": now.isoformat(),
                }
            ]
        },
    )


def _build_indexer(
    run_store: InMemoryOrgMemoryEmbeddingRunStore,
) -> tuple[
    OrgMemoryOpsIndexer,
    InMemoryShiftReportStore,
    InMemoryWeeklyReviewVersionStore,
    InMemoryTaskStore,
    InMemoryOrgMemoryChunkStore,
]:
    shift_report_store = InMemoryShiftReportStore()
    weekly_review_store = InMemoryWeeklyReviewVersionStore()
    task_store = InMemoryTaskStore()
    chunk_store = InMemoryOrgMemoryChunkStore()
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    usage_store = InMemoryOrgMemoryEmbeddingUsageStore()
    embedding_runner = OrgMemoryEmbeddingJobRunner(
        embedding_client=InMemoryEmbeddingClient(
            default_model="text-embedding-004",
            default_vector_dim=3,
        ),
        embedding_store=embedding_store,
        usage_store=usage_store,
        run_store=run_store,
    )
    indexer = OrgMemoryOpsIndexer(
        shift_report_store=shift_report_store,
        weekly_review_store=weekly_review_store,
        task_store=task_store,
        chunk_store=chunk_store,
        embedding_runner=embedding_runner,
        embedding_store=embedding_store,
        watermark_store=InMemoryOrgMemoryIndexWatermarkStore(),
    )
    return indexer, shift_report_store, weekly_review_store, task_store, chunk_store


def test_org_memory_ops_index_reads_enabled_sources_and_tags_records() -> None:
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    indexer, shift_report_store, weekly_review_store, task_store, chunk_store = _build_indexer(
        run_store
    )
    shift_report_store.create(_shift_report(now))
    weekly_review_store.create(_weekly_review(now))
    task_store.create(_task(now))

    config = _config(sources={"shift_reports": True, "weekly_reviews": True, "tasks": True})
    result = indexer.run(
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )

    chunks = chunk_store.list_all()
    assert result.total_records == 3
    assert len(chunks) == 3
    assert any(chunk.source_type == "shift_report" for chunk in chunks)
    assert any(chunk.source_type == "weekly_review" for chunk in chunks)
    assert any(chunk.source_type == "task" for chunk in chunks)
    shift_chunk = next(chunk for chunk in chunks if chunk.source_type == "shift_report")
    assert shift_chunk.source_id == "shift-1"
    assert shift_chunk.site_id == "site-1"
    task_chunk = next(chunk for chunk in chunks if chunk.source_type == "task")
    assert task_chunk.source_id == "task-1"
    assert task_chunk.site_id == "site-1"


def test_org_memory_ops_index_watermarks_skip_unchanged_records() -> None:
    now = datetime(2026, 1, 6, tzinfo=timezone.utc)
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    indexer, shift_report_store, _weekly_review_store, _task_store, chunk_store = _build_indexer(
        run_store
    )
    shift_report_store.create(_shift_report(now))

    config = _config(sources={"shift_reports": True})
    first = indexer.run(
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )
    first_chunks = len(chunk_store.list_all())
    assert first.total_records == 1
    assert first_chunks == 1

    second = indexer.run(
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )
    assert second.total_records == 1
    assert len(chunk_store.list_all()) == first_chunks
    assert len(run_store.list_all()) == 1
