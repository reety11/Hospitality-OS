from __future__ import annotations

from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.shift_reports import ShiftReportFollowupsService
from hospo_os.audit_log import InMemoryAuditLogStore


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "capture": {
            "shift_reports": {
                "enabled": True,
                "mode": "candidates_only",
                "max_candidates_per_shift_report": 5,
                "safety_bypass_enabled": True,
                "overflow_candidate_enabled": True,
                "overflow_bucket_id": "ops_overflow",
                "max_followups_chars_per_item": 400,
            }
        },
        "routing": {"triage_owner_role": "GM"},
    }


def _build_event(followups: list[dict]) -> dict:
    return {
        "name": "shift_report.submitted",
        "tenant_id": "tenant-1",
        "site_id": "site-1",
        "from_agent": "cadence_engine",
        "payload": {
            "source_id": "sr-1",
            "site_id": "site-1",
            "service_date": "2026-01-23",
            "service_name": "dinner",
            "followups": followups,
        },
    }


def test_shift_report_followups_caps_and_overflow() -> None:
    candidate_store = InMemoryCandidateStore()
    audit_log = InMemoryAuditLogStore()
    service = ShiftReportFollowupsService(
        candidate_store=candidate_store,
        audit_log=audit_log,
        policy_provider=_policy_provider,
    )
    followups = [{"bullet_id": f"b{i}", "bullet_text": f"Follow up {i}"} for i in range(1, 10)]
    result = service.handle_event(_build_event(followups))

    candidates = candidate_store.list_all()
    assert result is not None
    assert result["created_count"] == 6
    assert len(candidates) == 6

    overflow_candidates = [c for c in candidates if c.metadata.get("is_overflow")]
    assert len(overflow_candidates) == 1
    overflow = overflow_candidates[0]
    assert overflow.candidate_task_json.get("bucket_id") == "ops_overflow"
    summary = str(overflow.candidate_task_json.get("summary") or "")
    assert summary.count("- ") == 4

    assert any(entry.action == "shift_report_followups" for entry in audit_log.list_all())


def test_shift_report_followups_safety_bypass() -> None:
    candidate_store = InMemoryCandidateStore()
    audit_log = InMemoryAuditLogStore()
    service = ShiftReportFollowupsService(
        candidate_store=candidate_store,
        audit_log=audit_log,
        policy_provider=_policy_provider,
    )
    followups = [
        {"bullet_id": "b1", "bullet_text": "Fridge leaking - unsafe"},
        {"bullet_id": "b2", "bullet_text": "Order new menus"},
        {"bullet_id": "b3", "bullet_text": "Call supplier"},
        {"bullet_id": "b4", "bullet_text": "Fix table"},
    ]
    policy = _policy_provider("tenant-1", "site-1")
    policy["capture"]["shift_reports"]["max_candidates_per_shift_report"] = 2

    service = ShiftReportFollowupsService(
        candidate_store=candidate_store,
        audit_log=audit_log,
        policy_provider=lambda _t, _s: policy,
    )
    result = service.handle_event(_build_event(followups))

    candidates = candidate_store.list_all()
    assert result is not None
    assert result["created_count"] == 4
    assert len(candidates) == 4
    safety_candidates = [c for c in candidates if c.metadata.get("safety_bypass")]
    assert len(safety_candidates) == 1
    overflow_candidates = [c for c in candidates if c.metadata.get("is_overflow")]
    assert len(overflow_candidates) == 1


def test_shift_report_followups_idempotent_on_replay() -> None:
    candidate_store = InMemoryCandidateStore()
    audit_log = InMemoryAuditLogStore()
    service = ShiftReportFollowupsService(
        candidate_store=candidate_store,
        audit_log=audit_log,
        policy_provider=_policy_provider,
    )
    followups = [
        {"bullet_id": "b1", "bullet_text": "Follow up 1"},
        {"bullet_id": "b2", "bullet_text": "Follow up 2"},
        {"bullet_id": "b3", "bullet_text": "Follow up 3"},
        {"bullet_id": "b4", "bullet_text": "Follow up 4"},
        {"bullet_id": "b5", "bullet_text": "Follow up 5"},
        {"bullet_id": "b6", "bullet_text": "Follow up 6"},
    ]
    event = _build_event(followups)
    service.handle_event(event)
    service.handle_event(event)

    candidates = candidate_store.list_all()
    assert len(candidates) == 6
