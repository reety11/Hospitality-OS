from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    store_virtual_controller_document,
)
from hospo_os.virtual_controller.statement_parsing import (
    SupplierStatementParsingPipeline,
)


def _store_statement_document(
    document_id: str,
    *,
    text: str,
) -> InMemoryVirtualControllerDocumentStore:
    gcs = InMemoryGcsClient()
    store = InMemoryVirtualControllerDocumentStore()
    store_virtual_controller_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        site_id="site-1",
        document_id=document_id,
        file_name="statement.txt",
        data=text.encode("utf-8"),
        content_type="text/plain",
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    return store


def test_statement_parsing_extracts_refs_and_emits_event() -> None:
    text = (
        "Statement of Account\n"
        "Opening balance 0.00\n"
        "Invoice 1001 12/01/2026 120.00 UNPAID\n"
        "INV-1002 13/01/2026 95.50 PAID\n"
        "Closing balance 215.50\n"
    )
    store = _store_statement_document("stmt-1", text=text)
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()

    pipeline = SupplierStatementParsingPipeline(
        bq=bq,
        document_store=store,
        event_store=event_store,
    )

    outcome = pipeline.extract(
        tenant_id="tenant-1",
        site_id="site-1",
        document_id="stmt-1",
        document_type="supplier_statement",
        supplier_key="supplier-1",
        document_text=text,
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "processed"
    assert outcome.ref_count == 2
    statement_queries = [
        record for record in bq_client.queries if "supplier_statement_refs" in record.sql
    ]
    assert len(statement_queries) == 2
    params_list = [
        {param.name: param.value for param in record.parameters} for record in statement_queries
    ]
    assert any(params["invoice_number"] == "1001" for params in params_list)
    assert any(params["status_text"] == "PAID" for params in params_list)
    assert any(params.get("statement_line_id") for params in params_list)
    assert not any("invoice_headers" in record.sql for record in bq_client.queries)

    events = event_store.list_all()
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "supplier_statement.processed"
    assert event.payload["excluded_from_spend"] is True
    assert event.payload["invoice_ref_count"] == 2
