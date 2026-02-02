from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.grn_discrepancy import (
    DEFAULT_AMOUNT_TOLERANCE_GBP,
    DEFAULT_MATCH_WINDOW_DAYS,
    EVENT_TYPE_GRN_DISCREPANCY,
    TASK_TYPE_GRN_UNDER_DELIVERY,
    GrnDiscrepancyWorkflow,
)
from hospo_os.virtual_controller.schemas import EventEnvelope


def _build_grn_event(include_estimated_credit: bool = True) -> EventEnvelope:
    payload = {
        "delivery_id": "delivery-1",
        "supplier_key": "supplier-1",
        "item_key": "item-1",
        "po_qty": 10.0,
        "received_qty": 8.0,
        "discrepancy_qty": 2.0,
        "unit_cost_estimate_gbp": 4.0,
        "occurred_at": "2026-02-01T10:00:00Z",
        "source_record_id": "grn-record-1",
        "source_system": "inventory_connector",
    }
    if include_estimated_credit:
        payload["estimated_credit_value_gbp"] = 8.0
    return EventEnvelope(
        event_id="evt-grn-1",
        event_type=EVENT_TYPE_GRN_DISCREPANCY,
        occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        tenant_id="tenant-1",
        site_id="site-1",
        source_system="inventory_connector",
        source_record_id="grn-record-1",
        correlation_id=None,
        idempotency_key="tenant-1|delivery-1|item-1",
        payload=payload,
    )


def _build_invoice_event(is_credit_note: bool) -> EventEnvelope:
    return EventEnvelope(
        event_id="evt-inv-1",
        event_type="invoice.processed",
        occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        tenant_id="tenant-1",
        site_id=None,
        source_system="virtual_controller",
        source_record_id="doc-1",
        correlation_id=None,
        idempotency_key="tenant-1|doc-1|inv-1|invoice.processed",
        payload={
            "invoice_id": "inv-1",
            "is_credit_note": is_credit_note,
        },
    )


def test_grn_discrepancy_ingest_creates_rows_and_task() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    workflow = GrnDiscrepancyWorkflow(bq=bq)

    event = _build_grn_event(include_estimated_credit=False)
    outcome = workflow.ingest_event(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "submitted"
    assert outcome.task_type == TASK_TYPE_GRN_UNDER_DELIVERY
    assert outcome.estimated_credit_value_gbp == 8.0

    assert len(bq_client.queries) == 2
    task_record = next(
        record for record in bq_client.queries if TASK_TYPE_GRN_UNDER_DELIVERY in record.sql
    )
    assert "grn_discrepancies" in task_record.sql
    assert "tasks" in task_record.sql
    assert "audit_log" in task_record.sql

    task_params = {param.name: param.value for param in task_record.parameters}
    assert task_params["tenant_id"] == "tenant-1"
    assert task_params["delivery_id"] == "delivery-1"
    assert task_params["item_key"] == "item-1"

    discrepancy_record = next(
        record
        for record in bq_client.queries
        if "grn_discrepancies" in record.sql and TASK_TYPE_GRN_UNDER_DELIVERY not in record.sql
    )
    discrepancy_params = {param.name: param.value for param in discrepancy_record.parameters}
    assert discrepancy_params["delivery_id"] == "delivery-1"
    assert discrepancy_params["item_key"] == "item-1"
    assert discrepancy_params["estimated_credit_value_gbp"] == 8.0


def test_grn_discrepancy_ingest_skips_other_events() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    workflow = GrnDiscrepancyWorkflow(bq=bq)

    event = _build_invoice_event(is_credit_note=True)
    outcome = workflow.ingest_event(event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert outcome.status == "skipped"
    assert len(bq_client.queries) == 0


def test_grn_credit_note_match_runs_query() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    workflow = GrnDiscrepancyWorkflow(bq=bq)

    event = _build_invoice_event(is_credit_note=True)
    outcome = workflow.match_credit_note_event(
        event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc)
    )

    assert outcome.status == "submitted"
    assert outcome.invoice_id == "inv-1"
    assert outcome.match_window_days == DEFAULT_MATCH_WINDOW_DAYS

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "invoice_headers" in record.sql
    assert "invoice_lines" in record.sql
    assert "grn_discrepancies" in record.sql
    assert "tasks" in record.sql

    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["invoice_id"] == "inv-1"
    assert params["match_window_days"] == DEFAULT_MATCH_WINDOW_DAYS
    assert params["amount_tolerance_gbp"] == DEFAULT_AMOUNT_TOLERANCE_GBP


def test_grn_credit_note_match_skips_non_credit_notes() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    workflow = GrnDiscrepancyWorkflow(bq=bq)

    event = _build_invoice_event(is_credit_note=False)
    outcome = workflow.match_credit_note_event(
        event=event, now=datetime(2026, 2, 1, tzinfo=timezone.utc)
    )

    assert outcome.status == "skipped"
    assert len(bq_client.queries) == 0
