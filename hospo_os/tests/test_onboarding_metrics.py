from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hospo_os.audit_log import AuditLogEntry, InMemoryAuditLogStore
from hospo_os.event_log import EventLogEntry, InMemoryEventLogStore
from hospo_os.onboarding.connectors import InMemoryConnectorStatusStore
from hospo_os.onboarding.metrics import (
    OnboardingMetricsSources,
    build_onboarding_metrics_service,
)
from hospo_os.onboarding.state_machine import (
    RUN_STATUS_COMPLETED,
    RUN_STATUS_IN_PROGRESS,
    STEP_STATUS_COMPLETED,
    InMemoryOnboardingGateRunStore,
    InMemoryOnboardingRunStore,
    OnboardingGateRun,
    OnboardingRun,
    OnboardingStep,
)
from hospo_os.onboarding.xero_mapping import (
    CLARIFICATION_STATUS_OPEN,
    CLARIFICATION_STATUS_RESOLVED,
    ClarificationRequest,
    InMemoryClarificationStore,
)


def test_onboarding_metrics_rollup() -> None:
    now = datetime(2026, 1, 12, 10, 0, 0, tzinfo=timezone.utc)
    run_store = InMemoryOnboardingRunStore()
    gate_store = InMemoryOnboardingGateRunStore()
    connector_status_store = InMemoryConnectorStatusStore()
    audit_log = InMemoryAuditLogStore()
    event_store = InMemoryEventLogStore()
    clarification_store = InMemoryClarificationStore()

    run_store.create(
        OnboardingRun(
            tenant_id="tenant-1",
            onboarding_run_id="run-1",
            status=RUN_STATUS_COMPLETED,
            started_at=now - timedelta(hours=6),
            updated_at=now,
            completed_at=now,
            created_by_user_id="user-1",
            steps={
                "create_tenant": OnboardingStep(
                    name="create_tenant",
                    status=STEP_STATUS_COMPLETED,
                    updated_at=now,
                )
            },
            artifacts={},
        ),
        idempotency_key=None,
    )
    run_store.create(
        OnboardingRun(
            tenant_id="tenant-1",
            onboarding_run_id="run-2",
            status=RUN_STATUS_IN_PROGRESS,
            started_at=now - timedelta(hours=2),
            updated_at=now,
            completed_at=None,
            created_by_user_id="user-2",
            steps={},
            artifacts={},
        ),
        idempotency_key=None,
    )

    gate_store.create(
        OnboardingGateRun(
            tenant_id="tenant-1",
            gate_run_id="gate-1",
            onboarding_run_id="run-1",
            started_at=now - timedelta(hours=1),
            completed_at=now,
            status="failed",
            report={
                "checks": {
                    "connector_health": {"errors": ["missing_status:opentable"]},
                    "telegram_permissions": {"errors": ["site_managers_group_id"]},
                }
            },
        ),
        idempotency_key=None,
    )

    audit_log.log(
        AuditLogEntry(
            tenant_id="tenant-1",
            site_id=None,
            actor_id=None,
            action="onboarding_backfill_run",
            status="success",
            message=None,
            created_at=now,
            payload={"raw_payload_bytes": 1200},
        )
    )
    audit_log.log(
        AuditLogEntry(
            tenant_id="tenant-1",
            site_id=None,
            actor_id=None,
            action="onboarding_connector_health_check",
            status="failed",
            message="timeout",
            created_at=now,
            payload={"connector_name": "opentable"},
        )
    )
    audit_log.log(
        AuditLogEntry(
            tenant_id="tenant-1",
            site_id=None,
            actor_id=None,
            action="onboarding_llm_usage",
            status="success",
            message=None,
            created_at=now,
            payload={"prompt_tokens": 3, "completion_tokens": 7, "total_tokens": 10},
        )
    )

    event_store.record(
        EventLogEntry(
            event_id="evt-1",
            event_type="connector.auth.succeeded",
            occurred_at=now,
            received_at=now,
            tenant_id="tenant-1",
            site_id=None,
            source_system="onboarding",
            source_record_id="acct-1",
            correlation_id=None,
            idempotency_key="auth-1",
            payload={"connector_name": "opentable"},
        )
    )
    event_store.record(
        EventLogEntry(
            event_id="evt-2",
            event_type="connector.auth.failed",
            occurred_at=now,
            received_at=now,
            tenant_id="tenant-1",
            site_id=None,
            source_system="onboarding",
            source_record_id="acct-2",
            correlation_id=None,
            idempotency_key="auth-2",
            payload={"connector_name": "xero"},
        )
    )

    clarification_store.record(
        ClarificationRequest(
            tenant_id="tenant-1",
            clarification_id="clarify-1",
            status=CLARIFICATION_STATUS_OPEN,
            question="Q1",
            asked_to_user_id="user-1",
            asked_at=now - timedelta(hours=5),
            evidence={},
            resolution=None,
        )
    )
    clarification_store.record(
        ClarificationRequest(
            tenant_id="tenant-1",
            clarification_id="clarify-2",
            status=CLARIFICATION_STATUS_RESOLVED,
            question="Q2",
            asked_to_user_id="user-2",
            asked_at=now - timedelta(hours=4),
            evidence={},
            resolution={"decided_at": (now - timedelta(hours=1)).isoformat()},
        )
    )

    service = build_onboarding_metrics_service(
        sources=OnboardingMetricsSources(
            run_store=run_store,
            gate_store=gate_store,
            connector_status_store=connector_status_store,
            audit_log=audit_log,
            event_store=event_store,
            clarification_store=clarification_store,
        )
    )

    metrics = service.collect(tenant_id="tenant-1")
    assert metrics["onboarding_runs_started"] == 2
    assert metrics["onboarding_runs_completed"] == 1
    assert metrics["connector_auth_success_rate"] == 0.5
    assert metrics["connector_health_failures_count"] == 1
    assert metrics["backfill_bytes_processed"] == 1200
    assert metrics["clarifications_open_count"] == 1
    assert metrics["gate_pass_rate"] == 0.0
    assert metrics["gate_fail_reasons_top"][0]["reason"] == "missing_status:opentable"
    assert metrics["llm_tokens_used"]["total_tokens"] == 10
