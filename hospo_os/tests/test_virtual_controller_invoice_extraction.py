from __future__ import annotations

import json
from datetime import datetime, timezone

from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.llm.gemini import InMemoryLlmClient, LlmResponse, LlmUsage
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    store_virtual_controller_document,
)
from hospo_os.virtual_controller.invoice_extraction import (
    ExtractedInvoice,
    ExtractedInvoiceLine,
    GeminiInvoiceExtractor,
    InMemoryDocumentAiInvoiceParser,
    InvoiceExtractionPipeline,
    InvoiceExtractionSettings,
)


def _store_document(
    document_id: str = "doc-1",
) -> tuple[
    InMemoryGcsClient,
    InMemoryVirtualControllerDocumentStore,
]:
    gcs = InMemoryGcsClient()
    store = InMemoryVirtualControllerDocumentStore()
    store_virtual_controller_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        site_id="site-1",
        document_id=document_id,
        file_name="invoice.txt",
        data=b"Invoice 12345\nSubtotal 100.00\nVAT 20.00\nTotal 120.00",
        content_type="text/plain",
        received_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    return gcs, store


def _make_extraction(confidence: float = 0.95) -> ExtractedInvoice:
    return ExtractedInvoice(
        supplier_key="supplier-1",
        invoice_number="INV-123",
        invoice_date="2026-01-30",
        due_date="2026-02-15",
        currency="GBP",
        net_total_gbp=100.0,
        vat_total_gbp=20.0,
        gross_total_gbp=120.0,
        is_credit_note=False,
        extraction_confidence=confidence,
        lines=(
            ExtractedInvoiceLine(
                line_description="Milk",
                line_total_gbp=60.0,
                quantity=10.0,
                unit_price_gbp=6.0,
                uom="unit",
                vat_rate=0.2,
            ),
            ExtractedInvoiceLine(
                line_description="Bread",
                line_total_gbp=40.0,
                quantity=8.0,
                unit_price_gbp=5.0,
                uom="unit",
                vat_rate=0.2,
            ),
        ),
        source_system="document_ai_invoice_parser",
        source_record_id="docai-1",
    )


def test_invoice_extraction_prefers_document_ai_and_emits_event() -> None:
    _gcs, store = _store_document()
    extraction = _make_extraction()
    doc_ai = InMemoryDocumentAiInvoiceParser({"doc-1": extraction})
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()

    pipeline = InvoiceExtractionPipeline(
        bq=bq,
        document_store=store,
        event_store=event_store,
        document_ai=doc_ai,
    )

    outcome = pipeline.extract(
        tenant_id="tenant-1",
        site_id="site-1",
        document_id="doc-1",
        document_type="invoice",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "processed"
    sqls = [record.sql for record in bq_client.queries]
    assert any("invoice_headers" in sql for sql in sqls)
    assert any("invoice_lines" in sql for sql in sqls)
    assert any("category_predictions" in sql for sql in sqls)
    line_query = next(
        record
        for record in bq_client.queries
        if "invoice_lines" in record.sql
        and any(
            param.name == "line_description" and param.value == "Milk"
            for param in record.parameters
        )
    )
    line_params = {param.name: param.value for param in line_query.parameters}
    assert line_params["category_id"] == "food"
    assert line_params["category_confidence"] is not None
    prediction_query = next(
        record for record in bq_client.queries if "category_predictions" in record.sql
    )
    prediction_params = {param.name: param.value for param in prediction_query.parameters}
    assert prediction_params["category_id"] == "food"
    assert prediction_params["predictor"] == "deterministic"
    assert prediction_params["predictor_version"] == "v1"
    assert "line_keyword:milk" in prediction_params["reason_codes"]
    assert any("audit_log" in record.sql for record in bq_client.queries)
    events = event_store.list_all()
    assert len(events) == 1
    assert events[0].event_type == "invoice.processed"


def test_invoice_extraction_falls_back_to_gemini() -> None:
    _gcs, store = _store_document("doc-2")
    payload = {
        "supplier_key": "supplier-2",
        "invoice_number": "INV-456",
        "invoice_date": "2026-01-28",
        "due_date": "2026-02-10",
        "currency": "GBP",
        "net_total_gbp": 80.0,
        "vat_total_gbp": 16.0,
        "gross_total_gbp": 96.0,
        "is_credit_note": False,
        "extraction_confidence": 0.88,
        "lines": [
            {
                "line_description": "Cheese",
                "line_total_gbp": 80.0,
                "quantity": 4,
                "uom": "unit",
                "unit_price_gbp": 20.0,
                "vat_rate": 0.2,
            }
        ],
    }
    response = LlmResponse(
        output_text=json.dumps(payload),
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30),
    )
    llm_client = InMemoryLlmClient([response])
    gemini = GeminiInvoiceExtractor(llm_client=llm_client)
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()

    pipeline = InvoiceExtractionPipeline(
        bq=bq,
        document_store=store,
        event_store=event_store,
        gemini=gemini,
    )

    outcome = pipeline.extract(
        tenant_id="tenant-1",
        site_id="site-1",
        document_id="doc-2",
        document_type="invoice",
        document_text="Invoice INV-456 for cheese",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "processed"
    assert any("invoice_headers" in record.sql for record in bq_client.queries)
    assert any("audit_log" in record.sql for record in bq_client.queries)
    assert event_store.list_all()[0].event_type == "invoice.processed"


def test_invoice_extraction_creates_review_task_on_mismatch() -> None:
    _gcs, store = _store_document("doc-3")
    extraction = _make_extraction()
    mismatch = ExtractedInvoice(
        supplier_key=extraction.supplier_key,
        invoice_number=extraction.invoice_number,
        invoice_date=extraction.invoice_date,
        due_date=extraction.due_date,
        currency=extraction.currency,
        net_total_gbp=100.0,
        vat_total_gbp=20.0,
        gross_total_gbp=140.0,
        is_credit_note=extraction.is_credit_note,
        extraction_confidence=extraction.extraction_confidence,
        lines=extraction.lines,
        source_system=extraction.source_system,
        source_record_id=extraction.source_record_id,
    )
    doc_ai = InMemoryDocumentAiInvoiceParser({"doc-3": mismatch})
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()

    pipeline = InvoiceExtractionPipeline(
        bq=bq,
        document_store=store,
        event_store=event_store,
        document_ai=doc_ai,
    )

    outcome = pipeline.extract(
        tenant_id="tenant-1",
        site_id=None,
        document_id="doc-3",
        document_type="invoice",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "review_needed"
    assert not any("invoice_headers" in record.sql for record in bq_client.queries)
    task_query = next(record for record in bq_client.queries if "tasks" in record.sql)
    params = {param.name: param.value for param in task_query.parameters}
    bundle = params["evidence_bundle_json"]
    assert "totals_mismatch" in bundle["confidence_reason_codes"]
    assert any("audit_log" in record.sql for record in bq_client.queries)
    assert event_store.list_all() == []


def test_invoice_extraction_flags_low_confidence() -> None:
    _gcs, store = _store_document("doc-4")
    extraction = _make_extraction(confidence=0.4)
    doc_ai = InMemoryDocumentAiInvoiceParser({"doc-4": extraction})
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    settings = InvoiceExtractionSettings(min_confidence=0.8)

    pipeline = InvoiceExtractionPipeline(
        bq=bq,
        document_store=store,
        document_ai=doc_ai,
        settings=settings,
    )

    outcome = pipeline.extract(
        tenant_id="tenant-1",
        site_id=None,
        document_id="doc-4",
        document_type="invoice",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "review_needed"
    task_query = next(record for record in bq_client.queries if "tasks" in record.sql)
    params = {param.name: param.value for param in task_query.parameters}
    bundle = params["evidence_bundle_json"]
    assert "low_confidence" in bundle["confidence_reason_codes"]
    assert any("audit_log" in record.sql for record in bq_client.queries)


def test_invoice_extraction_skips_supplier_statement() -> None:
    _gcs, store = _store_document("doc-5")
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)

    pipeline = InvoiceExtractionPipeline(
        bq=bq,
        document_store=store,
    )

    outcome = pipeline.extract(
        tenant_id="tenant-1",
        site_id="site-1",
        document_id="doc-5",
        document_type="supplier_statement",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "skipped"
    assert len(bq_client.queries) == 1
    assert any("audit_log" in record.sql for record in bq_client.queries)
