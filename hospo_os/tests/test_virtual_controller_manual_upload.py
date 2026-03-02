from __future__ import annotations

from fastapi.testclient import TestClient

from hospo_os.app import create_app
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    compute_sha256,
)
from hospo_os.virtual_controller.manual_upload import (
    ManualUploadFile,
    ManualUploadIngestService,
    build_manual_upload_batch_idempotency_key,
    build_manual_upload_idempotency_key,
    build_manual_upload_ingest_event_id,
)


def _build_service() -> (
    tuple[
        ManualUploadIngestService,
        InMemoryGcsClient,
        InMemoryBqClient,
        InMemoryEventLogStore,
        InMemoryVirtualControllerDocumentStore,
    ]
):
    gcs = InMemoryGcsClient()
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()
    document_store = InMemoryVirtualControllerDocumentStore()
    service = ManualUploadIngestService(
        gcs=gcs,
        bq=bq,
        event_store=event_store,
        document_store=document_store,
        bucket="raw-bucket",
    )
    return service, gcs, bq_client, event_store, document_store


def test_manual_upload_service_writes_gcs_bq_and_events() -> None:
    service, gcs, bq_client, event_store, document_store = _build_service()
    files = [
        ManualUploadFile(
            file_name="invoice-1.pdf",
            content_type="application/pdf",
            data=b"pdf-data-1",
        ),
        ManualUploadFile(
            file_name="invoice-2.pdf",
            content_type="application/pdf",
            data=b"pdf-data-2",
        ),
    ]

    result = service.ingest(
        tenant_id="tenant_001",
        site_id="site_001",
        actor_id="actor-1",
        actor_roles=["Owner"],
        files=files,
        upload_id="upload-123",
        correlation_id="batch-1",
    )

    assert result.upload_id == "upload-123"
    assert result.ingest_event_id == build_manual_upload_ingest_event_id("tenant_001", "upload-123")
    assert gcs.get_object(result.manifest_gcs_uri).size_bytes > 0

    idempotency_keys = {entry.idempotency_key for entry in event_store.list_all()}
    expected_batch_key = build_manual_upload_batch_idempotency_key("tenant_001", "upload-123")
    assert expected_batch_key not in idempotency_keys
    for upload in files:
        sha256 = compute_sha256(upload.data)
        expected_key = build_manual_upload_idempotency_key("tenant_001", "upload-123", sha256)
        assert expected_key in idempotency_keys

    assert len(bq_client.queries) == 5
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    evidence_refs = audit_params["evidence_refs"]
    assert metadata.get("actor_role") == "Owner" or "Owner" in metadata.get("actor_roles", [])
    assert any(ref.get("type") == "gcs_uri" for ref in evidence_refs)
    for document in result.documents:
        record = document_store.get("tenant_001", document.document_id)
        assert record.document_id == document.document_id


def test_manual_upload_endpoint_accepts_multipart() -> None:
    service, _gcs, _bq_client, _event_store, _document_store = _build_service()
    app = create_app(manual_upload_service=service)
    identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
    assert identity_store is not None
    identity_store.issue_invite("invite-1", "tenant_001", ["owner"], ["site_001"], "admin")
    identity_store.claim_invite("invite-1", "actor-1", "hospo-1")

    client = TestClient(app)
    response = client.post(
        "/virtual-controller/upload",
        data={"tenant_id": "tenant_001", "site_id": "site_001", "actor_id": "actor-1"},
        files=[
            ("documents", ("invoice-1.pdf", b"pdf-data-1", "application/pdf")),
            ("documents", ("invoice-2.pdf", b"pdf-data-2", "application/pdf")),
        ],
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["ingest_event_id"]
    assert len(payload["documents"]) == 2


def test_manual_upload_endpoint_rejects_unauthorized_actor() -> None:
    service, _gcs, _bq_client, _event_store, _document_store = _build_service()
    app = create_app(manual_upload_service=service)
    identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
    assert identity_store is not None
    identity_store.issue_invite("invite-2", "tenant_001", ["gm"], ["site_001"], "admin")
    identity_store.claim_invite("invite-2", "actor-2", "hospo-2")

    client = TestClient(app)
    response = client.post(
        "/virtual-controller/upload",
        data={"tenant_id": "tenant_001", "site_id": "site_001", "actor_id": "actor-2"},
        files=[("documents", ("invoice-1.pdf", b"pdf-data-1", "application/pdf"))],
    )

    assert response.status_code == 403
