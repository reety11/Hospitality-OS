from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from hospo_os.action_hub.task_drafts import (
    TaskDraft,
    TaskDraftStore,
    expire_draft,
    is_draft_expired,
)
from hospo_os.audit_log import AuditLogEntry, AuditLogStore


def run_draft_expiry(
    *,
    tenant_id: str,
    draft_store: TaskDraftStore,
    audit_log: AuditLogStore,
    now_utc: datetime | None = None,
) -> list[TaskDraft]:
    now = now_utc or datetime.now(timezone.utc)
    drafts = [draft for draft in draft_store.list_all() if draft.tenant_id == tenant_id]
    expirable = [
        draft
        for draft in drafts
        if draft.status == "pending_confirm" and is_draft_expired(draft, now)
    ]
    expirable_sorted = sorted(expirable, key=lambda draft: (draft.expires_at, draft.draft_id))
    expired: list[TaskDraft] = []
    for draft in expirable_sorted:
        updated = expire_draft(draft)
        draft_store.update(updated)
        expired.append(updated)
        _log_audit(
            audit_log=audit_log,
            tenant_id=tenant_id,
            site_id=updated.site_id,
            payload={
                "draft_id": updated.draft_id,
                "expires_at": updated.expires_at.isoformat(),
                "trigger": "scheduled",
            },
            now=now,
        )
    return expired


def _log_audit(
    *,
    audit_log: AuditLogStore,
    tenant_id: str,
    site_id: str | None,
    payload: dict[str, Any],
    now: datetime,
) -> None:
    entry = AuditLogEntry(
        tenant_id=tenant_id,
        site_id=site_id,
        actor_id=None,
        action="draft_expired",
        status="success",
        message=None,
        created_at=now,
        payload=payload,
    )
    audit_log.log(entry)
