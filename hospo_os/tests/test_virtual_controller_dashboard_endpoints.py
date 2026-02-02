from __future__ import annotations

from fastapi.testclient import TestClient

from hospo_os.app import create_app
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.virtual_controller.dashboard import VirtualControllerDashboardService


def _build_app(config_provider=None) -> tuple[TestClient, InMemoryBqClient, object]:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    gcs = InMemoryGcsClient()
    service = VirtualControllerDashboardService(
        bq=bq,
        gcs=gcs,
        effective_config_provider=config_provider,
    )
    app = create_app(dashboard_service=service)
    identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
    assert identity_store is not None
    client = TestClient(app)
    return client, bq_client, identity_store


def _bind_user(
    identity_store,
    *,
    tenant_id: str,
    actor_id: str,
    roles: list[str],
    sites: list[str],
) -> None:
    token = f"invite-{actor_id}"
    identity_store.issue_invite(token, tenant_id, roles, sites, "admin")
    identity_store.claim_invite(token, actor_id, f"hospo-{actor_id}")


def test_dashboard_invoices_denies_gm() -> None:
    client, _bq_client, identity_store = _build_app()
    _bind_user(
        identity_store,
        tenant_id="tenant-1",
        actor_id="gm-1",
        roles=["gm"],
        sites=["site-1"],
    )

    response = client.get(
        "/dashboard/virtual-controller/invoices",
        params={"tenant_id": "tenant-1", "actor_id": "gm-1"},
    )

    assert response.status_code == 403


def test_dashboard_invoices_returns_signed_url_for_finance() -> None:
    client, bq_client, identity_store = _build_app()
    _bind_user(
        identity_store,
        tenant_id="tenant-1",
        actor_id="fin-1",
        roles=["finance"],
        sites=["site-1"],
    )

    bq_client.push_query_results(
        [
            {
                "invoice_id": "inv-1",
                "tenant_id": "tenant-1",
                "document_id": "doc-1",
                "supplier_key": "supplier-1",
                "invoice_number": "INV-001",
                "invoice_date": "2026-02-01",
                "due_date": "2026-02-10",
                "currency": "GBP",
                "net_total_gbp": 100.0,
                "vat_total_gbp": 20.0,
                "gross_total_gbp": 120.0,
                "is_credit_note": False,
                "extraction_confidence": 0.9,
                "evidence_gcs_uri": "gs://bucket/tenant-1/inv-1.pdf",
                "source_system": "manual",
                "source_record_id": "record-1",
            }
        ]
    )

    response = client.get(
        "/dashboard/virtual-controller/invoices",
        params={"tenant_id": "tenant-1", "actor_id": "fin-1"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["invoices"][0]["evidence_gcs_uri"].startswith("gs://")
    assert payload["invoices"][0]["evidence_signed_url"].startswith("https://signed.example/")


def test_dashboard_statements_strip_pdf_for_gm() -> None:
    client, bq_client, identity_store = _build_app()
    _bind_user(
        identity_store,
        tenant_id="tenant-1",
        actor_id="gm-2",
        roles=["gm"],
        sites=["site-1"],
    )

    bq_client.push_query_results(
        [
            {
                "statement_document_id": "stmt-1",
                "gcs_uri": "gs://bucket/tenant-1/stmt-1.pdf",
                "received_at": "2026-02-01T10:00:00Z",
                "processing_status": "processed",
                "classification_confidence": 0.88,
                "file_type": "application/pdf",
                "supplier_key": "supplier-1",
                "ref_count": 2,
                "total_amount_gbp": 200.0,
            }
        ]
    )

    response = client.get(
        "/dashboard/virtual-controller/statements",
        params={"tenant_id": "tenant-1", "actor_id": "gm-2"},
    )

    assert response.status_code == 200
    statement = response.json()["statements"][0]
    assert statement["gcs_uri"] is None
    assert "evidence_signed_url" not in statement


def test_dashboard_task_ack_updates_status() -> None:
    client, bq_client, identity_store = _build_app()
    _bind_user(
        identity_store,
        tenant_id="tenant-1",
        actor_id="gm-3",
        roles=["gm"],
        sites=["site-1"],
    )

    bq_client.push_query_results(
        [
            {
                "tenant_id": "tenant-1",
                "task_id": "task-1",
                "site_id": "site-1",
                "task_type": "invoice.missing_from_statement",
                "title": "Missing invoice",
                "summary": "",
                "severity": "P1",
                "status": "open",
                "assigned_role": "GM",
                "created_at": "2026-02-01T09:00:00Z",
                "updated_at": None,
                "due_at": None,
                "evidence_bundle_json": {"evidence_links": []},
                "approval_required": True,
                "approver_roles": ["Owner"],
            }
        ]
    )

    response = client.post(
        "/dashboard/virtual-controller/tasks/task-1/ack",
        params={"tenant_id": "tenant-1", "actor_id": "gm-3"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "in_progress"
    assert any("UPDATE" in record.sql for record in bq_client.queries)
    assert any("audit_log" in record.sql for record in bq_client.queries)


def test_dashboard_task_approve_logs_audit() -> None:
    client, bq_client, identity_store = _build_app()
    _bind_user(
        identity_store,
        tenant_id="tenant-1",
        actor_id="owner-1",
        roles=["owner"],
        sites=["site-1"],
    )

    bq_client.push_query_results(
        [
            {
                "tenant_id": "tenant-1",
                "task_id": "task-2",
                "site_id": "site-1",
                "task_type": "invoice.missing_from_statement",
                "title": "Missing invoice",
                "summary": "",
                "severity": "P1",
                "status": "open",
                "assigned_role": "GM",
                "created_at": "2026-02-01T09:00:00Z",
                "updated_at": None,
                "due_at": None,
                "evidence_bundle_json": {"evidence_links": []},
                "approval_required": True,
                "approver_roles": ["Owner"],
            }
        ]
    )

    response = client.post(
        "/dashboard/virtual-controller/tasks/task-2/approve",
        params={"tenant_id": "tenant-1", "actor_id": "owner-1"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "resolved"
    assert any("UPDATE" in record.sql for record in bq_client.queries)
    assert any("audit_log" in record.sql for record in bq_client.queries)
