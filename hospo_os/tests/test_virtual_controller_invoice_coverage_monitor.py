from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.invoice_coverage_monitor import (
    DEFAULT_COVERAGE_RATIO_THRESHOLD,
    DEFAULT_GRACE_DAYS,
    DEFAULT_LOOKBACK_DAYS,
    EVENT_TYPE_COVERAGE_LOW,
    TASK_TYPE_CADENCE_MISSING,
    InvoiceCoverageMonitorJob,
)


def test_invoice_coverage_monitor_runs_queries_and_emits_event() -> None:
    bq_client = InMemoryBqClient()
    bq_client.push_query_results(
        [
            {
                "expected_count": 5,
                "missing_count": 2,
                "coverage_ratio": 0.6,
                "missing_suppliers": ["supplier-a", "supplier-b"],
            }
        ]
    )
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()
    job = InvoiceCoverageMonitorJob(bq=bq, event_store=event_store)

    outcome = job.run_daily(
        tenant_id="tenant-1",
        site_id="site-1",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "submitted"
    assert outcome.task_type == TASK_TYPE_CADENCE_MISSING
    assert outcome.event_type == EVENT_TYPE_COVERAGE_LOW
    assert outcome.expected_count == 5
    assert outcome.missing_count == 2
    assert outcome.coverage_ratio == 0.6
    assert outcome.event_emitted is True

    assert len(bq_client.queries) == 2
    task_record = bq_client.queries[0]
    summary_record = bq_client.queries[1]
    assert "invoice_headers" in task_record.sql
    assert "tasks" in task_record.sql
    assert "audit_log" in task_record.sql
    assert TASK_TYPE_CADENCE_MISSING in task_record.sql
    assert "invoice_headers" in summary_record.sql

    params = {param.name: param.value for param in task_record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["site_id"] == "site-1"
    assert params["lookback_days"] == DEFAULT_LOOKBACK_DAYS
    assert params["grace_days"] == DEFAULT_GRACE_DAYS

    events = event_store.list_all()
    assert len(events) == 1
    event = events[0]
    assert event.event_type == EVENT_TYPE_COVERAGE_LOW
    assert event.payload["missing_count"] == 2
    assert event.payload["coverage_ratio"] == 0.6
    assert event.payload["coverage_ratio_threshold"] == DEFAULT_COVERAGE_RATIO_THRESHOLD


def test_invoice_coverage_monitor_skips_event_when_coverage_ok() -> None:
    bq_client = InMemoryBqClient()
    bq_client.push_query_results(
        [
            {
                "expected_count": 4,
                "missing_count": 0,
                "coverage_ratio": 1.0,
                "missing_suppliers": [],
            }
        ]
    )
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()
    job = InvoiceCoverageMonitorJob(bq=bq, event_store=event_store)

    outcome = job.run_daily(
        tenant_id="tenant-1",
        site_id=None,
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "submitted"
    assert outcome.expected_count == 4
    assert outcome.missing_count == 0
    assert outcome.event_emitted is False
    assert event_store.list_all() == []
