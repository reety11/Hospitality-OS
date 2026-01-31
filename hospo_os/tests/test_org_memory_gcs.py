from __future__ import annotations

import hashlib

import pytest

from hospo_os.org_memory.documents import (
    InMemoryOrgMemoryDocumentStore,
    generate_org_memory_signed_url,
    store_org_memory_document,
)
from hospo_os.storage.gcs import InMemoryGcsClient


def test_org_memory_gcs_upload_path_and_sha256() -> None:
    gcs = InMemoryGcsClient()
    store = InMemoryOrgMemoryDocumentStore()

    result = store_org_memory_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        doc_id="doc-1",
        file_name="handbook.pdf",
        data=b"hello-doc",
        content_type="application/pdf",
        allowed_roles=("GM", "Owner"),
        uploaded_by_user_id="user-1",
    )

    expected_sha = hashlib.sha256(b"hello-doc").hexdigest()
    assert result.record.version == 1
    assert result.record.sha256 == expected_sha
    assert (
        result.record.raw_gcs_uri
        == "gs://raw-bucket/tenants/tenant-1/org_memory/docs/doc-1/v1/handbook.pdf"
    )
    assert gcs.get_object(result.record.raw_gcs_uri).acl == "private"


def test_org_memory_gcs_dedupe_creates_new_version() -> None:
    gcs = InMemoryGcsClient()
    store = InMemoryOrgMemoryDocumentStore()

    first = store_org_memory_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        doc_id="doc-1",
        file_name="policy.pdf",
        data=b"same-bytes",
        content_type="application/pdf",
        allowed_roles=("GM",),
    )
    second = store_org_memory_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        doc_id="doc-1",
        file_name="policy.pdf",
        data=b"same-bytes",
        content_type="application/pdf",
        allowed_roles=("GM",),
    )

    assert second.record.version == 2
    assert second.dedupe_source == first.record
    assert second.reuse_embeddings is True
    assert (
        second.record.raw_gcs_uri
        == "gs://raw-bucket/tenants/tenant-1/org_memory/docs/doc-1/v2/policy.pdf"
    )


def test_org_memory_gcs_signed_url_requires_role_or_service() -> None:
    gcs = InMemoryGcsClient()
    store = InMemoryOrgMemoryDocumentStore()

    result = store_org_memory_document(
        gcs=gcs,
        store=store,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        doc_id="doc-2",
        file_name="menu.pdf",
        data=b"menu-bytes",
        content_type="application/pdf",
        allowed_roles=("GM",),
    )

    with pytest.raises(PermissionError):
        generate_org_memory_signed_url(
            gcs=gcs,
            gs_uri=result.record.raw_gcs_uri,
            ttl_seconds=60,
            requester_roles=("server",),
            allowed_roles=result.record.allowed_roles,
        )

    signed = generate_org_memory_signed_url(
        gcs=gcs,
        gs_uri=result.record.raw_gcs_uri,
        ttl_seconds=60,
        requester_roles=("GM",),
        allowed_roles=result.record.allowed_roles,
    )
    assert signed.startswith("https://signed.example/")

    signed_service = generate_org_memory_signed_url(
        gcs=gcs,
        gs_uri=result.record.raw_gcs_uri,
        ttl_seconds=60,
        requester_roles=(),
        allowed_roles=(),
        is_service_account=True,
    )
    assert signed_service.startswith("https://signed.example/")


def test_org_memory_gcs_rejects_public_acl() -> None:
    gcs = InMemoryGcsClient()
    store = InMemoryOrgMemoryDocumentStore()

    with pytest.raises(ValueError):
        store_org_memory_document(
            gcs=gcs,
            store=store,
            bucket="raw-bucket",
            tenant_id="tenant-1",
            doc_id="doc-3",
            file_name="public.pdf",
            data=b"content",
            content_type="application/pdf",
            acl="public-read",
        )
