from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hospo_os.action_hub.draft_expiry import run_draft_expiry
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore, TaskDraft
from hospo_os.audit_log import InMemoryAuditLogStore


def _make_draft(
    *,
    tenant_id: str,
    draft_id: str,
    status: str,
    expires_at: datetime,
    site_id: str | None = "site-1",
) -> TaskDraft:
    return TaskDraft(
        tenant_id=tenant_id,
        draft_id=draft_id,
        site_id=site_id,
        created_by_provider="telegram",
        created_by_provider_user_id="user-1",
        source_type="telegram_tagged",
        source_record_id=f"msg-{draft_id}",
        draft_task_json={"title": "Draft"},
        status=status,
        created_at=expires_at - timedelta(days=1),
        expires_at=expires_at,
    )


def test_run_draft_expiry_marks_expired_and_audits() -> None:
    now = datetime(2026, 1, 28, 12, 0, tzinfo=timezone.utc)
    draft_store = InMemoryTaskDraftStore()
    audit_log = InMemoryAuditLogStore()

    expired_early = _make_draft(
        tenant_id="tenant-1",
        draft_id="draft-a",
        status="pending_confirm",
        expires_at=now - timedelta(hours=2),
    )
    expired_late = _make_draft(
        tenant_id="tenant-1",
        draft_id="draft-b",
        status="pending_confirm",
        expires_at=now - timedelta(hours=1),
    )
    active = _make_draft(
        tenant_id="tenant-1",
        draft_id="draft-c",
        status="pending_confirm",
        expires_at=now + timedelta(hours=2),
    )
    confirmed = _make_draft(
        tenant_id="tenant-1",
        draft_id="draft-d",
        status="confirmed",
        expires_at=now - timedelta(hours=3),
    )
    other_tenant = _make_draft(
        tenant_id="tenant-2",
        draft_id="draft-e",
        status="pending_confirm",
        expires_at=now - timedelta(hours=4),
    )

    for draft in (expired_early, expired_late, active, confirmed, other_tenant):
        draft_store.create(draft)

    expired = run_draft_expiry(
        tenant_id="tenant-1",
        draft_store=draft_store,
        audit_log=audit_log,
        now_utc=now,
    )

    assert [draft.draft_id for draft in expired] == ["draft-a", "draft-b"]
    assert draft_store.get("tenant-1", "draft-a").status == "expired"
    assert draft_store.get("tenant-1", "draft-b").status == "expired"
    assert draft_store.get("tenant-1", "draft-c").status == "pending_confirm"
    assert draft_store.get("tenant-1", "draft-d").status == "confirmed"
    assert draft_store.get("tenant-2", "draft-e").status == "pending_confirm"

    entries = audit_log.list_all()
    assert len(entries) == 2
    assert all(entry.action == "draft_expired" for entry in entries)
    assert all(entry.payload.get("trigger") == "scheduled" for entry in entries)
