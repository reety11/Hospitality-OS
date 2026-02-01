from __future__ import annotations

from datetime import datetime, timezone

import pytest

from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    build_virtual_controller_document_object_path,
    generate_virtual_controller_signed_url,
    store_virtual_controller_document,
)


def test_virtual_controller_gcs_upload_path_and_sha256() -> None:
    gcs = InMemoryGcsClient()
    store = InMemoryVirtualControllerDocumentStore()
    received_at = datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc)

    stored = store_virtual_controller_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        site_id="site-9",
        document_id="doc-123",
        file_name="Invoice 01.pdf",
        data=b"invoice-bytes",
        content_type="application/pdf",
        received_at=received_at,
    )

    expected_path = (
        "gs://raw-bucket/tenants/tenant-1/sites/site-9/raw/invoices/2026/02/01/"
        "doc-123/Invoice_01.pdf"
    )
    assert stored.record.gcs_uri == expected_path
    assert stored.record.sha256 == (
        "4a64bec647eeafb614c3b4656017660284903c9185dafee1601b3a370535b8ca"
    )
    assert gcs.get_object(stored.record.gcs_uri).acl == "private"


def test_virtual_controller_build_path_with_unscoped_site() -> None:
    received_at = datetime(2026, 1, 15, 8, 0, tzinfo=timezone.utc)

    object_path = build_virtual_controller_document_object_path(
        tenant_id="tenant-2",
        site_id=None,
        document_id="doc-2",
        received_at=received_at,
        file_name="statement.pdf",
    )

    assert object_path == (
        "tenants/tenant-2/sites/unscoped/raw/invoices/2026/01/15/doc-2/statement.pdf"
    )


def test_virtual_controller_signed_url_requires_positive_ttl() -> None:
    gcs = InMemoryGcsClient()

    with pytest.raises(ValueError):
        generate_virtual_controller_signed_url(
            gcs=gcs,
            gs_uri="gs://bucket/tenants/tenant-1/sites/site/raw/invoices/2026/02/01/doc/doc.pdf",
            ttl_seconds=0,
        )


def test_virtual_controller_signed_url_uses_gcs_client() -> None:
    gcs = InMemoryGcsClient()

    signed = generate_virtual_controller_signed_url(
        gcs=gcs,
        gs_uri="gs://bucket/tenants/tenant-1/sites/site/raw/invoices/2026/02/01/doc/doc.pdf",
        ttl_seconds=300,
    )

    assert signed.startswith("https://signed.example/")


def test_virtual_controller_rejects_public_acl() -> None:
    gcs = InMemoryGcsClient()
    store = InMemoryVirtualControllerDocumentStore()

    with pytest.raises(ValueError):
        store_virtual_controller_document(
            gcs=gcs,
            store=store,
            bucket="raw-bucket",
            tenant_id="tenant-1",
            site_id=None,
            document_id="doc-999",
            file_name="public.pdf",
            data=b"bytes",
            content_type="application/pdf",
            acl="public-read",
        )
