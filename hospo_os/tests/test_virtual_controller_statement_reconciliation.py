from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.schemas import EventEnvelope
from hospo_os.virtual_controller.statement_reconciliation import (
    TASK_TYPE_MISSING_INVOICE,
    StatementReconciliationJob,
)


def _build_event(event_type: str) -> EventEnvelope:
    return EventEnvelope(
        event_id="evt-1",
        event_type=event_type,
        occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        tenant_id="tenant-1",
        site_id="site-1",
        source_system="virtual_controller",
        source_record_id="stmt-1",
        correlation_id="corr-1",
        idempotency_key="tenant-1|stmt-1|supplier_statement.processed",
        payload={
            "statement_document_id": "stmt-1",
            "supplier_key": "supplier-1",
        },
    )


def test_statement_reconciliation_runs_bq_query() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = StatementReconciliationJob(bq=bq)

    event = _build_event("supplier_statement.processed")
    outcome = job.reconcile(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "submitted"
    assert outcome.task_type == TASK_TYPE_MISSING_INVOICE

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "supplier_statement_refs" in record.sql
    assert "invoice_headers" in record.sql
    assert "tasks" in record.sql
    assert "audit_log" in record.sql
    assert TASK_TYPE_MISSING_INVOICE in record.sql

    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["statement_document_id"] == "stmt-1"
    assert params["supplier_key"] == "supplier-1"
    assert params["site_id"] == "site-1"


def test_statement_reconciliation_skips_non_statement_events() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = StatementReconciliationJob(bq=bq)

    event = _build_event("invoice.processed")
    outcome = job.reconcile(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "skipped"
    assert len(bq_client.queries) == 0
