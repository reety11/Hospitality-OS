from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from hospo_os.app import create_app
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    compute_sha256,
)
from hospo_os.virtual_controller.email_ingest import (
    InboundEmailIngestService,
    build_inbound_email_payload_object_path,
    build_ingest_idempotency_key,
    parse_inbound_email_payload,
)


def _load_fixture() -> dict:
    fixture_path = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "virtual_controller"
        / "inbound_email_webhook.json"
    )
    return json.loads(fixture_path.read_text())


def _build_service() -> (
    tuple[
        InboundEmailIngestService,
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
    service = InboundEmailIngestService(
        gcs=gcs,
        bq=bq,
        event_store=event_store,
        document_store=document_store,
        bucket="raw-bucket",
    )
    return service, gcs, bq_client, event_store, document_store


def test_email_ingest_service_writes_gcs_bq_and_events() -> None:
    fixture = _load_fixture()
    service, gcs, bq_client, event_store, document_store = _build_service()
    raw_payload = json.dumps(fixture).encode("utf-8")
    payload = parse_inbound_email_payload(
        fixture,
        raw_payload=raw_payload,
        raw_content_type="application/json",
    )

    result = service.ingest(
        tenant_id="tenant_001",
        site_id="site_001",
        payload=payload,
    )

    assert result.message_id == "sg_msg_123"
    assert len(result.attachments) == 2
    assert payload.occurred_at is not None
    expected_path = build_inbound_email_payload_object_path(
        tenant_id="tenant_001",
        site_id="site_001",
        provider="sendgrid",
        message_id="sg_msg_123",
        received_at=payload.occurred_at,
    )
    assert result.raw_payload_gcs_uri == f"gs://raw-bucket/{expected_path}"
    assert gcs.get_object(result.raw_payload_gcs_uri).size_bytes > 0

    idempotency_keys = {entry.idempotency_key for entry in event_store.list_all()}
    for attachment in payload.attachments:
        sha = compute_sha256(attachment.data)
        expected_key = build_ingest_idempotency_key("tenant_001", "sg_msg_123", sha)
        assert expected_key in idempotency_keys

    assert len(bq_client.queries) == 6
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    evidence_refs = audit_params["evidence_refs"]
    assert metadata.get("actor_role") == "system" or "system" in metadata.get("actor_roles", [])
    assert any(ref.get("type") == "gcs_uri" for ref in evidence_refs)
    document_ids = {attachment.document_id for attachment in result.attachments}
    for document_id in document_ids:
        record = document_store.get("tenant_001", document_id)
        assert record.document_id == document_id


def test_inbound_email_webhook_endpoint_accepts_json_payload() -> None:
    fixture = _load_fixture()
    service, _gcs, _bq_client, event_store, _document_store = _build_service()
    app = create_app(email_ingest_service=service)
    client = TestClient(app)

    response = client.post(
        "/integrations/email/webhook",
        params={"tenant_id": "tenant_001", "site_id": "site_001"},
        json=fixture,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["message_id"] == "sg_msg_123"
    assert len(payload["attachments"]) == 2
    assert len(event_store.list_all()) == 2
