from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.recurring_charge_detection import (
    ALERT_TYPE_OWNER_NOTIFY,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_SALES_WINDOW_DAYS,
    DEFAULT_WEEKLY_GAP_MAX_DAYS,
    DEFAULT_WEEKLY_GAP_MIN_DAYS,
    TASK_TYPE_RECURRING_CHARGE,
    RecurringChargeDetectionJob,
)
from hospo_os.virtual_controller.schemas import EventEnvelope


def _build_event(event_type: str) -> EventEnvelope:
    return EventEnvelope(
        event_id="evt-recurring-1",
        event_type=event_type,
        occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        tenant_id="tenant-1",
        site_id="site-1",
        source_system="virtual_controller",
        source_record_id="inv-1",
        correlation_id="corr-1",
        idempotency_key="tenant-1|inv-1|invoice.processed",
        payload={
            "invoice_id": "inv-1",
        },
    )


def test_recurring_charge_detection_runs_bq_query() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = RecurringChargeDetectionJob(bq=bq)

    event = _build_event("invoice.processed")
    outcome = job.detect(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "submitted"
    assert outcome.task_type == TASK_TYPE_RECURRING_CHARGE
    assert outcome.alert_type == ALERT_TYPE_OWNER_NOTIFY
    assert outcome.lookback_days == DEFAULT_LOOKBACK_DAYS
    assert outcome.sales_window_days == DEFAULT_SALES_WINDOW_DAYS

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "invoice_headers" in record.sql
    assert "invoice_lines" in record.sql
    assert "sales_daily" in record.sql
    assert "tenant_config" in record.sql
    assert "tasks" in record.sql
    assert "audit_log" in record.sql
    assert "alerts" in record.sql
    assert TASK_TYPE_RECURRING_CHARGE in record.sql
    assert ALERT_TYPE_OWNER_NOTIFY in record.sql

    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["invoice_id"] == "inv-1"
    assert params["site_id"] == "site-1"
    assert params["lookback_days"] == DEFAULT_LOOKBACK_DAYS
    assert params["sales_window_days"] == DEFAULT_SALES_WINDOW_DAYS
    assert params["weekly_gap_min_days"] == DEFAULT_WEEKLY_GAP_MIN_DAYS
    assert params["weekly_gap_max_days"] == DEFAULT_WEEKLY_GAP_MAX_DAYS


def test_recurring_charge_detection_skips_non_invoice_events() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = RecurringChargeDetectionJob(bq=bq)

    event = _build_event("supplier_statement.processed")
    outcome = job.detect(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "skipped"
    assert len(bq_client.queries) == 0
