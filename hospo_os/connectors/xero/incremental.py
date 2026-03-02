from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from uuid import uuid4

from hospo_os.connectors.cursors import ConnectorCursor, ConnectorCursorStore
from hospo_os.connectors.xero.backfill import (
    DEFAULT_RAW_BUCKET,
    DEFAULT_RAW_BUCKET_ENV,
    XeroAttachmentPayload,
    XeroBackfillPayload,
    XeroIndexStore,
    _build_bill_index_row,
    _build_contact_index_row,
    _build_xero_bill_line_rows,
    _build_xero_bill_row,
    _build_tracking_category_map,
    _clean_required,
    _coerce_payload,
    _extract_records,
    _is_ap_bill,
    _parse_xero_datetime,
    _resolve_site_id_from_tracking,
    _store_attachment_manifest,
    _store_bill_attachment,
    _fetch_invoice_attachment_bytes,
    build_xero_raw_object_path,
    build_xero_raw_prefix,
)
from hospo_os.connectors.xero.oauth import (
    XERO_VAT_SUPPORTED,
    XeroOAuthSettings,
    build_xero_accounting_client,
)
from hospo_os.connectors.xero.retry import call_with_retry
from hospo_os.storage.gcs import GcsClient, GcsObject
from hospo_os.storage.serialization import to_jsonable

XERO_CURSOR_TYPE_IF_MODIFIED_SINCE = "if_modified_since"
XERO_ENTITY_CONTACTS = "contacts"
XERO_ENTITY_BILLS = "bills"


@dataclass(frozen=True)
class XeroIncrementalRunResult:
    tenant_id: str
    run_id: str
    raw_gcs_uris: Mapping[str, str]
    counts: Mapping[str, int]
    cursor_updates: Mapping[str, str | None]
    status: str
    started_at: datetime
    finished_at: datetime


class XeroIncrementalClient:
    def fetch_contacts(
        self, *, tenant_id: str, if_modified_since: datetime | None = None
    ) -> XeroBackfillPayload:
        raise NotImplementedError

    def fetch_bills(
        self, *, tenant_id: str, if_modified_since: datetime | None = None
    ) -> XeroBackfillPayload:
        raise NotImplementedError

    def fetch_bill_attachments(
        self, *, tenant_id: str, bill_id: str
    ) -> list[XeroAttachmentPayload]:
        raise NotImplementedError


class XeroApiIncrementalClient(XeroIncrementalClient):
    def __init__(
        self,
        *,
        settings: XeroOAuthSettings,
        token_payload: Mapping[str, Any],
        xero_tenant_id: str | None = None,
    ) -> None:
        self._accounting_api, self._xero_tenant_id = build_xero_accounting_client(
            settings=settings,
            token_payload=token_payload,
            xero_tenant_id=xero_tenant_id,
        )

    def fetch_contacts(
        self, *, tenant_id: str, if_modified_since: datetime | None = None
    ) -> XeroBackfillPayload:
        if if_modified_since is None:
            contacts = call_with_retry(
                lambda: self._accounting_api.get_contacts(self._xero_tenant_id)
            )
        else:
            contacts = call_with_retry(
                lambda: self._accounting_api.get_contacts(
                    self._xero_tenant_id, if_modified_since=if_modified_since
                )
            )
        payload = _coerce_payload(contacts)
        records = _extract_records(payload, keys=("Contacts", "contacts"))
        return XeroBackfillPayload(records=records, raw_payload=payload)

    def fetch_bills(
        self, *, tenant_id: str, if_modified_since: datetime | None = None
    ) -> XeroBackfillPayload:
        if if_modified_since is None:
            invoices = call_with_retry(
                lambda: self._accounting_api.get_invoices(self._xero_tenant_id)
            )
        else:
            invoices = call_with_retry(
                lambda: self._accounting_api.get_invoices(
                    self._xero_tenant_id, if_modified_since=if_modified_since
                )
            )
        payload = _coerce_payload(invoices)
        records = _extract_records(payload, keys=("Invoices", "invoices"))
        filtered = [record for record in records if _is_ap_bill(record)]
        return XeroBackfillPayload(records=filtered, raw_payload=payload)

    def fetch_bill_attachments(
        self, *, tenant_id: str, bill_id: str
    ) -> list[XeroAttachmentPayload]:
        attachments = call_with_retry(
            lambda: self._accounting_api.get_invoice_attachments(self._xero_tenant_id, bill_id)
        )
        payload = _coerce_payload(attachments)
        records = _extract_records(payload, keys=("Attachments", "attachments"))
        results: list[XeroAttachmentPayload] = []
        for record in records:
            filename = _clean_optional(record.get("FileName") or record.get("file_name"))
            if not filename:
                continue
            content_type = _clean_optional(record.get("MimeType") or record.get("mime_type"))
            data = _fetch_invoice_attachment_bytes(
                self._accounting_api, self._xero_tenant_id, bill_id, filename
            )
            results.append(
                XeroAttachmentPayload(
                    file_name=filename,
                    content_type=content_type,
                    data=data,
                    metadata=record,
                )
            )
        return results


class InMemoryXeroIncrementalClient(XeroIncrementalClient):
    def __init__(
        self,
        *,
        contacts: XeroBackfillPayload | None = None,
        bills: XeroBackfillPayload | None = None,
        bill_attachments: Mapping[str, Sequence[XeroAttachmentPayload]] | None = None,
    ) -> None:
        self._default_contacts = contacts or XeroBackfillPayload(records=())
        self._default_bills = bills or XeroBackfillPayload(records=())
        self._bill_attachments = dict(bill_attachments or {})
        self._contacts_by_cursor: dict[str, XeroBackfillPayload] = {}
        self._bills_by_cursor: dict[str, XeroBackfillPayload] = {}
        self._calls: list[tuple[str, str, datetime | None]] = []

    def seed_contacts(
        self, *, if_modified_since: datetime | str | None, payload: XeroBackfillPayload
    ) -> None:
        self._contacts_by_cursor[_cursor_key(if_modified_since)] = payload

    def seed_bills(
        self, *, if_modified_since: datetime | str | None, payload: XeroBackfillPayload
    ) -> None:
        self._bills_by_cursor[_cursor_key(if_modified_since)] = payload

    def fetch_contacts(
        self, *, tenant_id: str, if_modified_since: datetime | None = None
    ) -> XeroBackfillPayload:
        self._calls.append((XERO_ENTITY_CONTACTS, tenant_id, if_modified_since))
        key = _cursor_key(if_modified_since)
        return self._contacts_by_cursor.get(key, self._default_contacts)

    def fetch_bills(
        self, *, tenant_id: str, if_modified_since: datetime | None = None
    ) -> XeroBackfillPayload:
        self._calls.append((XERO_ENTITY_BILLS, tenant_id, if_modified_since))
        key = _cursor_key(if_modified_since)
        return self._bills_by_cursor.get(key, self._default_bills)

    def fetch_bill_attachments(
        self, *, tenant_id: str, bill_id: str
    ) -> list[XeroAttachmentPayload]:
        self._calls.append(("bill_attachments", tenant_id, None))
        return list(self._bill_attachments.get(bill_id, ()))

    def list_calls(self) -> list[tuple[str, str, datetime | None]]:
        return list(self._calls)


class XeroIncrementalSyncService:
    def __init__(
        self,
        *,
        client: XeroIncrementalClient,
        index_store: XeroIndexStore,
        cursor_store: ConnectorCursorStore,
        gcs: GcsClient,
        raw_bucket: str | None = None,
        include_attachments: bool = True,
        tracking_category_site_map: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self._client = client
        self._index_store = index_store
        self._cursor_store = cursor_store
        self._gcs = gcs
        self._raw_bucket = raw_bucket or os.environ.get(DEFAULT_RAW_BUCKET_ENV, DEFAULT_RAW_BUCKET)
        self._include_attachments = include_attachments
        self._tracking_category_site_map = _build_tracking_category_map(
            tracking_category_site_map or ()
        )

    def run_incremental(
        self,
        *,
        tenant_id: str,
        site_id: str | None = None,
        now_utc: datetime | None = None,
    ) -> XeroIncrementalRunResult:
        cleaned_tenant = _clean_required(tenant_id, "tenant_id")
        cleaned_site = _clean_optional(site_id)
        run_id = uuid4().hex
        started_at = now_utc or datetime.now(timezone.utc)
        status = "success"
        error_summary: str | None = None
        counts: dict[str, int] = {}
        raw_gcs_uris: dict[str, str] = {}
        cursor_updates: dict[str, str | None] = {}
        attachments_manifest: list[dict[str, Any]] = []

        try:
            contacts_cursor = self._load_cursor(
                tenant_id=cleaned_tenant,
                site_id=cleaned_site,
                entity_name=XERO_ENTITY_CONTACTS,
            )
            contacts_payload = self._client.fetch_contacts(
                tenant_id=cleaned_tenant, if_modified_since=contacts_cursor
            )
            contacts_obj = self._store_raw_payload(
                tenant_id=cleaned_tenant,
                entity=XERO_ENTITY_CONTACTS,
                payload=contacts_payload,
                captured_at=started_at,
                run_id=run_id,
                if_modified_since=contacts_cursor,
            )
            raw_gcs_uris[XERO_ENTITY_CONTACTS] = contacts_obj.gs_uri
            counts[XERO_ENTITY_CONTACTS] = contacts_payload.record_count
            for record in contacts_payload.records:
                index_row = _build_contact_index_row(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=contacts_obj.gs_uri,
                )
                self._index_store.upsert_contacts_index(tenant_id=cleaned_tenant, record=index_row)
            next_contacts_cursor = _resolve_next_cursor(
                records=contacts_payload.records,
                fallback=started_at,
                existing_cursor=contacts_cursor,
            )
            if next_contacts_cursor is not None:
                cursor_updates[XERO_ENTITY_CONTACTS] = next_contacts_cursor.isoformat()
                self._cursor_store.upsert(
                    ConnectorCursor(
                        tenant_id=cleaned_tenant,
                        connector_name="xero",
                        site_id=cleaned_site,
                        entity_name=XERO_ENTITY_CONTACTS,
                        cursor_type=XERO_CURSOR_TYPE_IF_MODIFIED_SINCE,
                        cursor_value=next_contacts_cursor.isoformat(),
                        updated_at=started_at,
                    )
                )

            bills_cursor = self._load_cursor(
                tenant_id=cleaned_tenant,
                site_id=cleaned_site,
                entity_name=XERO_ENTITY_BILLS,
            )
            bills_payload = self._client.fetch_bills(
                tenant_id=cleaned_tenant, if_modified_since=bills_cursor
            )
            bills_obj = self._store_raw_payload(
                tenant_id=cleaned_tenant,
                entity=XERO_ENTITY_BILLS,
                payload=bills_payload,
                captured_at=started_at,
                run_id=run_id,
                if_modified_since=bills_cursor,
            )
            raw_gcs_uris[XERO_ENTITY_BILLS] = bills_obj.gs_uri
            counts[XERO_ENTITY_BILLS] = bills_payload.record_count
            for record in bills_payload.records:
                if not _is_ap_bill(record):
                    continue
                site_id = _resolve_site_id_from_tracking(
                    record=record, tracking_map=self._tracking_category_site_map
                )
                index_row = _build_bill_index_row(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=bills_obj.gs_uri,
                    site_id=site_id,
                )
                if index_row is None:
                    continue
                self._index_store.upsert_bills_index(tenant_id=cleaned_tenant, record=index_row)
                bill_row = _build_xero_bill_row(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=bills_obj.gs_uri,
                    site_id=site_id,
                )
                if bill_row is None:
                    continue
                self._index_store.upsert_xero_bill(tenant_id=cleaned_tenant, record=bill_row)
                for line_row in _build_xero_bill_line_rows(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=bills_obj.gs_uri,
                    bill_id=bill_row["xero_bill_id"],
                    site_id=site_id,
                ):
                    self._index_store.upsert_xero_bill_line(
                        tenant_id=cleaned_tenant, record=line_row
                    )
                if self._include_attachments:
                    try:
                        attachments = self._client.fetch_bill_attachments(
                            tenant_id=cleaned_tenant, bill_id=bill_row["xero_bill_id"]
                        )
                    except Exception:  # pragma: no cover - best-effort
                        attachments = []
                    for attachment in attachments:
                        uploaded = _store_bill_attachment(
                            gcs=self._gcs,
                            bucket=self._raw_bucket,
                            tenant_id=cleaned_tenant,
                            bill_id=bill_row["xero_bill_id"],
                            attachment=attachment,
                        )
                        if uploaded is None:
                            continue
                        attachments_manifest.append(
                            {
                                "tenant_id": cleaned_tenant,
                                "xero_bill_id": bill_row["xero_bill_id"],
                                "file_name": attachment.file_name,
                                "content_type": attachment.content_type,
                                "raw_gcs_uri": uploaded.gs_uri,
                            }
                        )
            next_bills_cursor = _resolve_next_cursor(
                records=bills_payload.records,
                fallback=started_at,
                existing_cursor=bills_cursor,
            )
            if next_bills_cursor is not None:
                cursor_updates[XERO_ENTITY_BILLS] = next_bills_cursor.isoformat()
                self._cursor_store.upsert(
                    ConnectorCursor(
                        tenant_id=cleaned_tenant,
                        connector_name="xero",
                        site_id=cleaned_site,
                        entity_name=XERO_ENTITY_BILLS,
                        cursor_type=XERO_CURSOR_TYPE_IF_MODIFIED_SINCE,
                        cursor_value=next_bills_cursor.isoformat(),
                        updated_at=started_at,
                    )
                )
        except Exception as exc:  # pragma: no cover - defensive logging
            status = "failed"
            error_summary = str(exc)
            raise
        finally:
            finished_at = datetime.now(timezone.utc)
            if attachments_manifest:
                attachments_obj = _store_attachment_manifest(
                    gcs=self._gcs,
                    bucket=self._raw_bucket,
                    tenant_id=cleaned_tenant,
                    captured_at=started_at,
                    run_id=run_id,
                    manifest=attachments_manifest,
                )
                raw_gcs_uris["bill_attachments"] = attachments_obj.gs_uri
                counts["bill_attachments"] = len(attachments_manifest)
            metrics = {
                "counts": dict(counts),
                "raw_gcs_uris": dict(raw_gcs_uris),
                "cursor_updates": dict(cursor_updates),
                "vat_supported": XERO_VAT_SUPPORTED,
            }
            run_row = {
                "tenant_id": cleaned_tenant,
                "run_id": run_id,
                "started_at": started_at,
                "finished_at": finished_at,
                "status": status,
                "error_summary": error_summary,
                "raw_gcs_prefix": build_xero_raw_prefix(
                    bucket=self._raw_bucket, tenant_id=cleaned_tenant
                ),
                "metrics": metrics,
            }
            self._index_store.upsert_run(tenant_id=cleaned_tenant, record=run_row)

        return XeroIncrementalRunResult(
            tenant_id=cleaned_tenant,
            run_id=run_id,
            raw_gcs_uris=raw_gcs_uris,
            counts=counts,
            cursor_updates=cursor_updates,
            status=status,
            started_at=started_at,
            finished_at=finished_at,
        )

    def _store_raw_payload(
        self,
        *,
        tenant_id: str,
        entity: str,
        payload: XeroBackfillPayload,
        captured_at: datetime,
        run_id: str,
        if_modified_since: datetime | None,
    ) -> GcsObject:
        raw_payload = {
            "tenant_id": tenant_id,
            "entity": entity,
            "captured_at": captured_at.isoformat(),
            "run_id": run_id,
            "if_modified_since": if_modified_since.isoformat() if if_modified_since else None,
            "payload": payload.raw_payload_or_default(),
        }
        raw_payload = to_jsonable(raw_payload)
        object_path = build_xero_raw_object_path(
            tenant_id=tenant_id,
            entity=entity,
            captured_at=captured_at,
            run_id=run_id,
        )
        payload_bytes = json.dumps(raw_payload, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        return self._gcs.upload_bytes(
            bucket=self._raw_bucket,
            object_path=object_path,
            data=payload_bytes,
            content_type="application/json",
            acl="private",
        )

    def _load_cursor(
        self, *, tenant_id: str, site_id: str | None, entity_name: str
    ) -> datetime | None:
        cursor = self._cursor_store.get(
            tenant_id=tenant_id,
            connector_name="xero",
            site_id=site_id,
            entity_name=entity_name,
        )
        if not cursor:
            return None
        if cursor.cursor_type and cursor.cursor_type != XERO_CURSOR_TYPE_IF_MODIFIED_SINCE:
            return None
        return _parse_xero_datetime(cursor.cursor_value)


def _resolve_next_cursor(
    *, records: Sequence[Mapping[str, Any]], fallback: datetime, existing_cursor: datetime | None
) -> datetime | None:
    latest: datetime | None = None
    for record in records:
        updated_at = _parse_xero_datetime(record.get("UpdatedDateUTC") or record.get("updated_at"))
        if updated_at is None:
            continue
        if latest is None or updated_at > latest:
            latest = updated_at
    candidate = latest or fallback
    if existing_cursor and candidate < existing_cursor:
        return existing_cursor
    return candidate


def _cursor_key(value: datetime | str | None) -> str:
    if value is None:
        return "none"
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


__all__ = [
    "InMemoryXeroIncrementalClient",
    "XeroApiIncrementalClient",
    "XeroIncrementalClient",
    "XeroIncrementalRunResult",
    "XeroIncrementalSyncService",
    "XERO_CURSOR_TYPE_IF_MODIFIED_SINCE",
    "XERO_ENTITY_BILLS",
    "XERO_ENTITY_CONTACTS",
]
