from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.duplicate_invoice_detection import (
    DEFAULT_DATE_WINDOW_DAYS,
    TASK_TYPE_DUPLICATE_INVOICE,
    DuplicateInvoiceDetectionJob,
)
from hospo_os.virtual_controller.schemas import EventEnvelope


def _build_event(event_type: str) -> EventEnvelope:
    return EventEnvelope(
        event_id="evt-dup-1",
        event_type=event_type,
        occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        tenant_id="tenant-1",
        site_id="site-1",
        source_system="virtual_controller",
        source_record_id="doc-1",
        correlation_id="corr-1",
        idempotency_key="tenant-1|doc-1|inv-1|invoice.processed",
        payload={
            "invoice_id": "inv-1",
        },
    )


def test_duplicate_invoice_detection_runs_bq_query() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = DuplicateInvoiceDetectionJob(bq=bq)

    event = _build_event("invoice.processed")
    outcome = job.detect(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "submitted"
    assert outcome.task_type == TASK_TYPE_DUPLICATE_INVOICE
    assert outcome.date_window_days == DEFAULT_DATE_WINDOW_DAYS

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "invoice_headers" in record.sql
    assert "tasks" in record.sql
    assert "audit_log" in record.sql
    assert TASK_TYPE_DUPLICATE_INVOICE in record.sql

    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["invoice_id"] == "inv-1"
    assert params["site_id"] == "site-1"
    assert params["date_window_days"] == DEFAULT_DATE_WINDOW_DAYS


def test_duplicate_invoice_detection_skips_non_invoice_events() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = DuplicateInvoiceDetectionJob(bq=bq)

    event = _build_event("supplier_statement.processed")
    outcome = job.detect(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "skipped"
    assert len(bq_client.queries) == 0
