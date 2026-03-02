from __future__ import annotations

import json
import os
import re
import inspect
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha1
from typing import Any, Mapping, Sequence
from uuid import uuid4

from hospo_os.connectors.xero.bq import (
    RAW_XERO_BILLS_INDEX_TABLE,
    RAW_XERO_CONTACTS_INDEX_TABLE,
    RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE,
    RAW_XERO_RUNS_TABLE,
    XERO_BILL_LINES_TABLE,
    XERO_BILLS_TABLE,
)
from hospo_os.connectors.xero.oauth import (
    XERO_VAT_SUPPORTED,
    XeroOAuthSettings,
    build_xero_accounting_client,
)
from hospo_os.connectors.xero.retry import call_with_retry
from hospo_os.storage import BigQueryAdapter
from hospo_os.storage.serialization import to_jsonable
from hospo_os.storage.gcs import GcsClient, GcsObject
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES

DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_RAW_BUCKET = "hospo-raw"
DEFAULT_XERO_SOURCE_SYSTEM = "xero"
XERO_REPORT_BANK_SUMMARY = "bank_summary"
XERO_REPORT_PROFIT_AND_LOSS = "profit_and_loss"
XERO_REPORT_TRIAL_BALANCE = "trial_balance"


@dataclass(frozen=True)
class XeroBackfillWindow:
    start_date: date
    end_date: date

    def as_dict(self) -> dict[str, str]:
        return {"start_date": self.start_date.isoformat(), "end_date": self.end_date.isoformat()}


@dataclass(frozen=True)
class XeroBackfillPayload:
    records: Sequence[Mapping[str, Any]]
    raw_payload: Mapping[str, Any] | None = None

    @property
    def record_count(self) -> int:
        return len(self.records)

    def raw_payload_or_default(self) -> Mapping[str, Any]:
        if self.raw_payload is not None:
            return self.raw_payload
        return {"records": list(self.records)}


@dataclass(frozen=True)
class XeroReportPayload:
    report: Mapping[str, Any] | None
    raw_payload: Mapping[str, Any] | None = None

    def raw_payload_or_default(self) -> Mapping[str, Any]:
        if self.raw_payload is not None:
            return self.raw_payload
        return dict(self.report or {})


@dataclass(frozen=True)
class XeroBackfillRunResult:
    tenant_id: str
    run_id: str
    window: XeroBackfillWindow
    raw_gcs_uris: Mapping[str, str]
    counts: Mapping[str, int]
    status: str
    started_at: datetime
    finished_at: datetime


@dataclass(frozen=True)
class XeroReportSnapshotMeta:
    snapshot_id: str
    snapshot_type: str
    period_start: date
    period_end: date
    as_of: datetime


@dataclass(frozen=True)
class XeroAttachmentPayload:
    file_name: str
    content_type: str | None
    data: bytes | None
    metadata: Mapping[str, Any]


class XeroBackfillClient:
    def fetch_contacts(self, *, tenant_id: str) -> XeroBackfillPayload:
        raise NotImplementedError

    def fetch_bills(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroBackfillPayload:
        raise NotImplementedError

    def fetch_bank_summary(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        raise NotImplementedError

    def fetch_profit_and_loss(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        raise NotImplementedError

    def fetch_trial_balance(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        raise NotImplementedError

    def fetch_tracking_categories(self, *, tenant_id: str) -> XeroBackfillPayload:
        raise NotImplementedError

    def fetch_bill_attachments(
        self, *, tenant_id: str, bill_id: str
    ) -> list[XeroAttachmentPayload]:
        raise NotImplementedError


class XeroApiBackfillClient(XeroBackfillClient):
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

    def fetch_contacts(self, *, tenant_id: str) -> XeroBackfillPayload:
        contacts = call_with_retry(lambda: self._accounting_api.get_contacts(self._xero_tenant_id))
        payload = _coerce_payload(contacts)
        records = _extract_records(payload, keys=("Contacts", "contacts"))
        return XeroBackfillPayload(records=records, raw_payload=payload)

    def fetch_bills(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroBackfillPayload:
        invoices = call_with_retry(lambda: self._accounting_api.get_invoices(self._xero_tenant_id))
        payload = _coerce_payload(invoices)
        records = _extract_records(payload, keys=("Invoices", "invoices"))
        filtered = [
            record
            for record in records
            if _is_ap_bill(record) and _bill_in_window(record, start_date, end_date)
        ]
        return XeroBackfillPayload(records=filtered, raw_payload=payload)

    def fetch_bank_summary(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        report = call_with_retry(
            lambda: self._accounting_api.get_report_bank_summary(
                self._xero_tenant_id, from_date=start_date, to_date=end_date
            )
        )
        payload = _coerce_payload(report)
        report_record = _extract_first_report(payload)
        return XeroReportPayload(report=report_record, raw_payload=payload)

    def fetch_profit_and_loss(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        report = call_with_retry(
            lambda: _call_report_with_window(
                self._accounting_api.get_report_profit_and_loss,
                self._xero_tenant_id,
                start_date,
                end_date,
            )
        )
        payload = _coerce_payload(report)
        report_record = _extract_first_report(payload)
        return XeroReportPayload(report=report_record, raw_payload=payload)

    def fetch_trial_balance(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        report = call_with_retry(
            lambda: _call_report_with_window(
                self._accounting_api.get_report_trial_balance,
                self._xero_tenant_id,
                start_date,
                end_date,
            )
        )
        payload = _coerce_payload(report)
        report_record = _extract_first_report(payload)
        return XeroReportPayload(report=report_record, raw_payload=payload)

    def fetch_tracking_categories(self, *, tenant_id: str) -> XeroBackfillPayload:
        categories = call_with_retry(
            lambda: self._accounting_api.get_tracking_categories(self._xero_tenant_id)
        )
        payload = _coerce_payload(categories)
        records = _extract_records(payload, keys=("TrackingCategories", "tracking_categories"))
        return XeroBackfillPayload(records=records, raw_payload=payload)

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
            filename = _coerce_str(record.get("FileName") or record.get("file_name"))
            if not filename:
                continue
            content_type = _coerce_str(record.get("MimeType") or record.get("mime_type"))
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


class InMemoryXeroBackfillClient(XeroBackfillClient):
    def __init__(
        self,
        *,
        contacts: XeroBackfillPayload | None = None,
        bills: XeroBackfillPayload | None = None,
        bank_summary: XeroReportPayload | None = None,
        profit_and_loss: XeroReportPayload | None = None,
        trial_balance: XeroReportPayload | None = None,
        tracking_categories: XeroBackfillPayload | None = None,
        bill_attachments: Mapping[str, Sequence[XeroAttachmentPayload]] | None = None,
    ) -> None:
        self._contacts = contacts or XeroBackfillPayload(records=())
        self._bills = bills or XeroBackfillPayload(records=())
        self._bank_summary = bank_summary or XeroReportPayload(report=None, raw_payload={})
        self._profit_and_loss = (
            profit_and_loss or XeroReportPayload(report=None, raw_payload={})
        )
        self._trial_balance = trial_balance or XeroReportPayload(report=None, raw_payload={})
        self._tracking_categories = tracking_categories or XeroBackfillPayload(records=())
        self._bill_attachments = dict(bill_attachments or {})
        self._calls: list[tuple[str, str, date | None, date | None]] = []

    def fetch_contacts(self, *, tenant_id: str) -> XeroBackfillPayload:
        self._calls.append(("contacts", tenant_id, None, None))
        return self._contacts

    def fetch_bills(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroBackfillPayload:
        self._calls.append(("bills", tenant_id, start_date, end_date))
        return self._bills

    def fetch_bank_summary(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        self._calls.append(("bank_summary", tenant_id, start_date, end_date))
        return self._bank_summary

    def fetch_profit_and_loss(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        self._calls.append(("profit_and_loss", tenant_id, start_date, end_date))
        return self._profit_and_loss

    def fetch_trial_balance(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroReportPayload:
        self._calls.append(("trial_balance", tenant_id, start_date, end_date))
        return self._trial_balance

    def fetch_tracking_categories(self, *, tenant_id: str) -> XeroBackfillPayload:
        self._calls.append(("tracking_categories", tenant_id, None, None))
        return self._tracking_categories

    def fetch_bill_attachments(
        self, *, tenant_id: str, bill_id: str
    ) -> list[XeroAttachmentPayload]:
        self._calls.append(("bill_attachments", tenant_id, None, None))
        return list(self._bill_attachments.get(bill_id, ()))

    def list_calls(self) -> list[tuple[str, str, date | None, date | None]]:
        return list(self._calls)


class XeroIndexStore:
    def upsert_run(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def upsert_contacts_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def upsert_bills_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def upsert_xero_bill(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def upsert_xero_bill_line(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def upsert_ledger_snapshot_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def upsert_bank_balance_snapshot(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        raise NotImplementedError


class BigQueryXeroIndexStore(XeroIndexStore):
    def __init__(self, *, bq: BigQueryAdapter) -> None:
        self._bq = bq

    def upsert_run(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(RAW_XERO_RUNS_TABLE, dataset, record)

    def upsert_contacts_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(RAW_XERO_CONTACTS_INDEX_TABLE, dataset, record)

    def upsert_bills_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(RAW_XERO_BILLS_INDEX_TABLE, dataset, record)

    def upsert_xero_bill(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(XERO_BILLS_TABLE, dataset, record)

    def upsert_xero_bill_line(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(XERO_BILL_LINES_TABLE, dataset, record)

    def upsert_ledger_snapshot_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE, dataset, record)

    def upsert_bank_balance_snapshot(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(VIRTUAL_CONTROLLER_TABLES["bank_balance_snapshots"], dataset, record)


class InMemoryXeroIndexStore(XeroIndexStore):
    def __init__(self) -> None:
        self._tables: dict[str, dict[tuple[Any, ...], Mapping[str, Any]]] = {
            RAW_XERO_RUNS_TABLE.name: {},
            RAW_XERO_CONTACTS_INDEX_TABLE.name: {},
            RAW_XERO_BILLS_INDEX_TABLE.name: {},
            RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE.name: {},
            XERO_BILLS_TABLE.name: {},
            XERO_BILL_LINES_TABLE.name: {},
            VIRTUAL_CONTROLLER_TABLES["bank_balance_snapshots"].name: {},
        }

    def upsert_run(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(RAW_XERO_RUNS_TABLE, record)

    def upsert_contacts_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(RAW_XERO_CONTACTS_INDEX_TABLE, record)

    def upsert_bills_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(RAW_XERO_BILLS_INDEX_TABLE, record)

    def upsert_xero_bill(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(XERO_BILLS_TABLE, record)

    def upsert_xero_bill_line(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(XERO_BILL_LINES_TABLE, record)

    def upsert_ledger_snapshot_index(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE, record)

    def upsert_bank_balance_snapshot(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        self._upsert(VIRTUAL_CONTROLLER_TABLES["bank_balance_snapshots"], record)

    def list_records(self, table_name: str) -> list[Mapping[str, Any]]:
        return list(self._tables.get(table_name, {}).values())

    def _upsert(self, table: Any, record: Mapping[str, Any]) -> None:
        key = tuple(record.get(field) for field in table.primary_key)
        self._tables[table.name][key] = dict(record)


class XeroBackfillService:
    def __init__(
        self,
        *,
        client: XeroBackfillClient,
        index_store: XeroIndexStore,
        gcs: GcsClient,
        raw_bucket: str | None = None,
        include_tracking_categories: bool = True,
        include_attachments: bool = True,
        tracking_category_site_map: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self._client = client
        self._index_store = index_store
        self._gcs = gcs
        self._raw_bucket = raw_bucket or os.environ.get(DEFAULT_RAW_BUCKET_ENV, DEFAULT_RAW_BUCKET)
        self._include_tracking_categories = include_tracking_categories
        self._include_attachments = include_attachments
        self._tracking_category_site_map = _build_tracking_category_map(
            tracking_category_site_map or ()
        )

    def run_backfill(
        self,
        *,
        tenant_id: str,
        window: XeroBackfillWindow,
        now_utc: datetime | None = None,
    ) -> XeroBackfillRunResult:
        cleaned_tenant = _clean_required(tenant_id, "tenant_id")
        run_id = uuid4().hex
        started_at = now_utc or datetime.now(timezone.utc)
        status = "success"
        error_summary: str | None = None
        counts: dict[str, int] = {}
        raw_gcs_uris: dict[str, str] = {}
        attachments_manifest: list[dict[str, Any]] = []

        try:
            if self._include_tracking_categories:
                tracking_payload = self._client.fetch_tracking_categories(tenant_id=cleaned_tenant)
                tracking_obj = self._store_raw_payload(
                    tenant_id=cleaned_tenant,
                    entity="tracking_categories",
                    window=window,
                    payload=tracking_payload,
                    captured_at=started_at,
                    run_id=run_id,
                )
                raw_gcs_uris["tracking_categories"] = tracking_obj.gs_uri
                counts["tracking_categories"] = tracking_payload.record_count
            contacts_payload = self._client.fetch_contacts(tenant_id=cleaned_tenant)
            contacts_obj = self._store_raw_payload(
                tenant_id=cleaned_tenant,
                entity="contacts",
                window=window,
                payload=contacts_payload,
                captured_at=started_at,
                run_id=run_id,
            )
            raw_gcs_uris["contacts"] = contacts_obj.gs_uri
            counts["contacts"] = contacts_payload.record_count
            for record in contacts_payload.records:
                index_row = _build_contact_index_row(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=contacts_obj.gs_uri,
                )
                self._index_store.upsert_contacts_index(tenant_id=cleaned_tenant, record=index_row)

            bills_payload = self._client.fetch_bills(
                tenant_id=cleaned_tenant,
                start_date=window.start_date,
                end_date=window.end_date,
            )
            bills_obj = self._store_raw_payload(
                tenant_id=cleaned_tenant,
                entity="bills",
                window=window,
                payload=bills_payload,
                captured_at=started_at,
                run_id=run_id,
            )
            raw_gcs_uris["bills"] = bills_obj.gs_uri
            counts["bills"] = bills_payload.record_count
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
                            tenant_id=cleaned_tenant,
                            bill_id=bill_row["xero_bill_id"],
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

            bank_summary_payload = self._client.fetch_bank_summary(
                tenant_id=cleaned_tenant,
                start_date=window.start_date,
                end_date=window.end_date,
            )
            bank_summary_obj = self._store_raw_report_payload(
                tenant_id=cleaned_tenant,
                entity="bank_summary",
                window=window,
                payload=bank_summary_payload,
                captured_at=started_at,
                run_id=run_id,
            )
            raw_gcs_uris["bank_summary"] = bank_summary_obj.gs_uri
            report_payload = bank_summary_payload.raw_payload_or_default()
            report = bank_summary_payload.report or _extract_first_report(report_payload)
            if report:
                snapshot_meta = _resolve_report_snapshot_meta(
                    report=report,
                    fallback_start=window.start_date,
                    fallback_end=window.end_date,
                    captured_at=started_at,
                    snapshot_type=XERO_REPORT_BANK_SUMMARY,
                )
                index_row = _build_ledger_snapshot_index_row(
                    tenant_id=cleaned_tenant,
                    snapshot_id=snapshot_meta.snapshot_id,
                    snapshot_type=snapshot_meta.snapshot_type,
                    period_start=snapshot_meta.period_start,
                    period_end=snapshot_meta.period_end,
                    as_of=snapshot_meta.as_of,
                    raw_gcs_uri=bank_summary_obj.gs_uri,
                )
                self._index_store.upsert_ledger_snapshot_index(
                    tenant_id=cleaned_tenant, record=index_row
                )
                bank_rows = _extract_bank_balance_rows(
                    report=report,
                    tenant_id=cleaned_tenant,
                    snapshot_id=snapshot_meta.snapshot_id,
                    as_of=snapshot_meta.as_of,
                    raw_gcs_uri=bank_summary_obj.gs_uri,
                    snapshot_type=snapshot_meta.snapshot_type,
                    source_system=DEFAULT_XERO_SOURCE_SYSTEM,
                )
            else:
                bank_rows = []
            counts["bank_summary"] = len(bank_rows)
            for row in bank_rows:
                self._index_store.upsert_bank_balance_snapshot(
                    tenant_id=cleaned_tenant,
                    record=row,
                )

            # Profit & Loss snapshot
            pnl_payload = self._client.fetch_profit_and_loss(
                tenant_id=cleaned_tenant,
                start_date=window.start_date,
                end_date=window.end_date,
            )
            pnl_obj = self._store_raw_report_payload(
                tenant_id=cleaned_tenant,
                entity="profit_and_loss",
                window=window,
                payload=pnl_payload,
                captured_at=started_at,
                run_id=run_id,
            )
            raw_gcs_uris["profit_and_loss"] = pnl_obj.gs_uri
            pnl_report = pnl_payload.report or _extract_first_report(
                pnl_payload.raw_payload_or_default()
            )
            if pnl_report:
                pnl_meta = _resolve_report_snapshot_meta(
                    report=pnl_report,
                    fallback_start=window.start_date,
                    fallback_end=window.end_date,
                    captured_at=started_at,
                    snapshot_type=XERO_REPORT_PROFIT_AND_LOSS,
                )
                pnl_index_row = _build_ledger_snapshot_index_row(
                    tenant_id=cleaned_tenant,
                    snapshot_id=pnl_meta.snapshot_id,
                    snapshot_type=pnl_meta.snapshot_type,
                    period_start=pnl_meta.period_start,
                    period_end=pnl_meta.period_end,
                    as_of=pnl_meta.as_of,
                    raw_gcs_uri=pnl_obj.gs_uri,
                )
                self._index_store.upsert_ledger_snapshot_index(
                    tenant_id=cleaned_tenant, record=pnl_index_row
                )
                counts["profit_and_loss"] = 1
            else:
                counts["profit_and_loss"] = 0

            # Trial Balance snapshot
            trial_payload = self._client.fetch_trial_balance(
                tenant_id=cleaned_tenant,
                start_date=window.start_date,
                end_date=window.end_date,
            )
            trial_obj = self._store_raw_report_payload(
                tenant_id=cleaned_tenant,
                entity="trial_balance",
                window=window,
                payload=trial_payload,
                captured_at=started_at,
                run_id=run_id,
            )
            raw_gcs_uris["trial_balance"] = trial_obj.gs_uri
            trial_report = trial_payload.report or _extract_first_report(
                trial_payload.raw_payload_or_default()
            )
            if trial_report:
                trial_meta = _resolve_report_snapshot_meta(
                    report=trial_report,
                    fallback_start=window.start_date,
                    fallback_end=window.end_date,
                    captured_at=started_at,
                    snapshot_type=XERO_REPORT_TRIAL_BALANCE,
                )
                trial_index_row = _build_ledger_snapshot_index_row(
                    tenant_id=cleaned_tenant,
                    snapshot_id=trial_meta.snapshot_id,
                    snapshot_type=trial_meta.snapshot_type,
                    period_start=trial_meta.period_start,
                    period_end=trial_meta.period_end,
                    as_of=trial_meta.as_of,
                    raw_gcs_uri=trial_obj.gs_uri,
                )
                self._index_store.upsert_ledger_snapshot_index(
                    tenant_id=cleaned_tenant, record=trial_index_row
                )
                counts["trial_balance"] = 1
            else:
                counts["trial_balance"] = 0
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

        return XeroBackfillRunResult(
            tenant_id=cleaned_tenant,
            run_id=run_id,
            window=window,
            raw_gcs_uris=raw_gcs_uris,
            counts=counts,
            status=status,
            started_at=started_at,
            finished_at=finished_at,
        )

    def _store_raw_payload(
        self,
        *,
        tenant_id: str,
        entity: str,
        window: XeroBackfillWindow,
        payload: XeroBackfillPayload,
        captured_at: datetime,
        run_id: str,
    ) -> GcsObject:
        raw_payload = {
            "tenant_id": tenant_id,
            "entity": entity,
            "window_start": window.start_date.isoformat(),
            "window_end": window.end_date.isoformat(),
            "captured_at": captured_at.isoformat(),
            "run_id": run_id,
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

    def _store_raw_report_payload(
        self,
        *,
        tenant_id: str,
        entity: str,
        window: XeroBackfillWindow,
        payload: XeroReportPayload,
        captured_at: datetime,
        run_id: str,
    ) -> GcsObject:
        raw_payload = {
            "tenant_id": tenant_id,
            "entity": entity,
            "window_start": window.start_date.isoformat(),
            "window_end": window.end_date.isoformat(),
            "captured_at": captured_at.isoformat(),
            "run_id": run_id,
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


def resolve_xero_backfill_window(
    *,
    months: int,
    now_utc: datetime | None = None,
) -> XeroBackfillWindow:
    if months <= 0:
        raise ValueError("months must be positive")
    now = now_utc or datetime.now(timezone.utc)
    end_date = now.date()
    start_date = _subtract_months(end_date, months)
    return XeroBackfillWindow(start_date=start_date, end_date=end_date)


def build_xero_raw_prefix(*, bucket: str, tenant_id: str) -> str:
    cleaned = _clean_required(tenant_id, "tenant_id")
    return f"gs://{bucket}/tenants/{cleaned}/raw/xero"


def build_xero_raw_object_path(
    *,
    tenant_id: str,
    entity: str,
    captured_at: datetime,
    run_id: str,
) -> str:
    cleaned = _clean_required(tenant_id, "tenant_id")
    cleaned_entity = _clean_required(entity, "entity")
    day = captured_at.date().isoformat()
    return f"tenants/{cleaned}/raw/xero/{cleaned_entity}/{day}/{run_id}.json"


def _build_contact_index_row(
    *,
    tenant_id: str,
    record: Mapping[str, Any],
    raw_gcs_uri: str,
) -> dict[str, Any]:
    contact_id = _extract_contact_id(record)
    updated_at = _parse_xero_datetime(record.get("UpdatedDateUTC") or record.get("updated_at"))
    idempotency_key = _build_idempotency_key(
        tenant_id=tenant_id,
        entity="contacts",
        record_id=contact_id,
        updated_at=updated_at,
    )
    return {
        "tenant_id": tenant_id,
        "xero_contact_id": contact_id,
        "updated_at": updated_at,
        "is_supplier": _coerce_bool(record.get("IsSupplier")),
        "is_customer": _coerce_bool(record.get("IsCustomer")),
        "name": _coerce_str(record.get("Name") or record.get("name")),
        "email": _coerce_str(record.get("EmailAddress") or record.get("email")),
        "phone": _extract_contact_phone(record),
        "raw_gcs_uri": raw_gcs_uri,
        "idempotency_key": idempotency_key,
    }


def _build_bill_index_row(
    *,
    tenant_id: str,
    record: Mapping[str, Any],
    raw_gcs_uri: str,
    site_id: str | None = None,
) -> dict[str, Any] | None:
    if not _is_ap_bill(record):
        return None
    bill_id = _extract_invoice_id(record)
    updated_at = _parse_xero_datetime(record.get("UpdatedDateUTC") or record.get("updated_at"))
    bill_date = _parse_xero_date(record.get("Date") or record.get("bill_date"))
    due_date = _parse_xero_date(record.get("DueDate") or record.get("due_date"))
    contact_id = _extract_contact_id_from_invoice(record)
    idempotency_key = _build_idempotency_key(
        tenant_id=tenant_id,
        entity="bills",
        record_id=bill_id,
        updated_at=updated_at,
    )
    return {
        "tenant_id": tenant_id,
        "xero_bill_id": bill_id,
        "site_id": site_id,
        "updated_at": updated_at,
        "bill_status": _coerce_str(record.get("Status") or record.get("status")),
        "bill_date": bill_date,
        "due_date": due_date,
        "contact_id": contact_id,
        "currency": _coerce_str(record.get("CurrencyCode") or record.get("currency")),
        "total": record.get("Total") if record.get("Total") is not None else record.get("total"),
        "amount_due": record.get("AmountDue")
        if record.get("AmountDue") is not None
        else record.get("amount_due"),
        "raw_gcs_uri": raw_gcs_uri,
        "idempotency_key": idempotency_key,
    }


def _build_xero_bill_row(
    *,
    tenant_id: str,
    record: Mapping[str, Any],
    raw_gcs_uri: str,
    site_id: str | None = None,
) -> dict[str, Any] | None:
    if not _is_ap_bill(record):
        return None
    bill_id = _extract_invoice_id(record)
    updated_at = _parse_xero_datetime(record.get("UpdatedDateUTC") or record.get("updated_at"))
    bill_date = _parse_xero_date(record.get("Date") or record.get("bill_date"))
    due_date = _parse_xero_date(record.get("DueDate") or record.get("due_date"))
    contact_id = _extract_contact_id_from_invoice(record)
    contact_name = _extract_contact_name_from_invoice(record)
    return {
        "tenant_id": tenant_id,
        "xero_bill_id": bill_id,
        "site_id": site_id,
        "updated_at": updated_at,
        "status": _coerce_str(record.get("Status") or record.get("status")),
        "bill_date": bill_date,
        "due_date": due_date,
        "contact_id": contact_id,
        "contact_name": _coerce_str(contact_name),
        "currency": _coerce_str(record.get("CurrencyCode") or record.get("currency")),
        "total": record.get("Total") if record.get("Total") is not None else record.get("total"),
        "amount_due": record.get("AmountDue")
        if record.get("AmountDue") is not None
        else record.get("amount_due"),
        "raw_gcs_uri": raw_gcs_uri,
        "source_system": DEFAULT_XERO_SOURCE_SYSTEM,
        "source_record_id": bill_id,
    }


def _build_xero_bill_line_rows(
    *,
    tenant_id: str,
    record: Mapping[str, Any],
    raw_gcs_uri: str,
    bill_id: str | None = None,
    site_id: str | None = None,
) -> list[dict[str, Any]]:
    if not _is_ap_bill(record):
        return []
    bill_id = bill_id or _extract_invoice_id(record)
    rows: list[dict[str, Any]] = []
    for line_index, line_item in enumerate(_extract_line_items(record)):
        line_id = _build_line_id(bill_id, line_index, line_item)
        description = _coerce_str(line_item.get("Description") or line_item.get("description"))
        rows.append(
            {
                "tenant_id": tenant_id,
                "xero_bill_id": bill_id,
                "line_id": line_id,
                "site_id": site_id,
                "description": description,
                "quantity": line_item.get("Quantity")
                if line_item.get("Quantity") is not None
                else line_item.get("quantity"),
                "unit_amount": line_item.get("UnitAmount")
                if line_item.get("UnitAmount") is not None
                else line_item.get("unit_amount"),
                "account_code": _coerce_str(
                    line_item.get("AccountCode") or line_item.get("account_code")
                ),
                "tax_type": _coerce_str(line_item.get("TaxType") or line_item.get("tax_type")),
                "line_amount": line_item.get("LineAmount")
                if line_item.get("LineAmount") is not None
                else line_item.get("line_amount"),
                "raw_gcs_uri": raw_gcs_uri,
                "source_system": DEFAULT_XERO_SOURCE_SYSTEM,
                "source_record_id": f"{bill_id}:{line_id}",
            }
        )
    return rows


def _build_idempotency_key(
    *, tenant_id: str, entity: str, record_id: str, updated_at: datetime | None
) -> str:
    stamp = updated_at.isoformat() if isinstance(updated_at, datetime) else "unknown"
    return f"{tenant_id}|{DEFAULT_XERO_SOURCE_SYSTEM}|{entity}|{record_id}|{stamp}"


def _build_tracking_category_map(
    entries: Sequence[Mapping[str, Any]]
) -> dict[tuple[str, str], str]:
    mapping: dict[tuple[str, str], str] = {}
    for entry in entries:
        category = _coerce_str(entry.get("category_name") or entry.get("category")) or ""
        option = _coerce_str(entry.get("option_name") or entry.get("option")) or ""
        site_id = _coerce_str(entry.get("site_id") or entry.get("site")) or ""
        if not category or not option or not site_id:
            continue
        mapping[(category.lower(), option.lower())] = site_id
    return mapping


def _resolve_site_id_from_tracking(
    *, record: Mapping[str, Any], tracking_map: Mapping[tuple[str, str], str]
) -> str | None:
    if not tracking_map:
        return None
    for line_item in _extract_line_items(record):
        tracking = line_item.get("Tracking") or line_item.get("tracking") or []
        if isinstance(tracking, Mapping):
            tracking = [tracking]
        if not isinstance(tracking, list):
            continue
        for entry in tracking:
            if not isinstance(entry, Mapping):
                continue
            category = _coerce_str(
                entry.get("Name")
                or entry.get("name")
                or entry.get("TrackingCategoryName")
                or entry.get("tracking_category_name")
            )
            option = _coerce_str(
                entry.get("Option")
                or entry.get("option")
                or entry.get("TrackingOptionName")
                or entry.get("tracking_option_name")
            )
            if not category or not option:
                continue
            site_id = tracking_map.get((category.lower(), option.lower()))
            if site_id:
                return site_id
    return None


def _sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")


def _attachment_object_path(*, tenant_id: str, bill_id: str, file_name: str) -> str:
    cleaned = _clean_required(tenant_id, "tenant_id")
    cleaned_bill = _clean_required(bill_id, "bill_id")
    safe_name = _sanitize_filename(file_name) or "attachment.bin"
    return f"tenants/{cleaned}/raw/xero/attachments/{cleaned_bill}/{safe_name}"


def _store_bill_attachment(
    *,
    gcs: GcsClient,
    bucket: str,
    tenant_id: str,
    bill_id: str,
    attachment: XeroAttachmentPayload,
) -> GcsObject | None:
    if attachment.data is None:
        return None
    object_path = _attachment_object_path(
        tenant_id=tenant_id, bill_id=bill_id, file_name=attachment.file_name
    )
    content_type = attachment.content_type or "application/octet-stream"
    return gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=attachment.data,
        content_type=content_type,
        acl="private",
    )


def _store_attachment_manifest(
    *,
    gcs: GcsClient,
    bucket: str,
    tenant_id: str,
    captured_at: datetime,
    run_id: str,
    manifest: Sequence[Mapping[str, Any]],
) -> GcsObject:
    raw_payload = {
        "tenant_id": tenant_id,
        "entity": "bill_attachments",
        "captured_at": captured_at.isoformat(),
        "run_id": run_id,
        "attachments": list(manifest),
    }
    raw_payload = to_jsonable(raw_payload)
    object_path = build_xero_raw_object_path(
        tenant_id=tenant_id,
        entity="bill_attachments",
        captured_at=captured_at,
        run_id=run_id,
    )
    payload_bytes = json.dumps(raw_payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=payload_bytes,
        content_type="application/json",
        acl="private",
    )


def _coerce_attachment_bytes(payload: Any) -> bytes | None:
    if payload is None:
        return None
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    if hasattr(payload, "data") and isinstance(payload.data, (bytes, bytearray)):
        return bytes(payload.data)
    read_fn = getattr(payload, "read", None)
    if callable(read_fn):
        try:
            data = read_fn()
        except Exception:  # pragma: no cover - defensive
            return None
        if isinstance(data, (bytes, bytearray)):
            return bytes(data)
    return None


def _fetch_invoice_attachment_bytes(
    accounting_api: Any, xero_tenant_id: str, bill_id: str, file_name: str
) -> bytes | None:
    downloader = getattr(accounting_api, "get_invoice_attachment_by_file_name", None)
    if not callable(downloader):
        return None
    payload = call_with_retry(lambda: downloader(xero_tenant_id, bill_id, file_name))
    return _coerce_attachment_bytes(payload)


def _extract_contact_phone(record: Mapping[str, Any]) -> str | None:
    phones = record.get("Phones") or record.get("phones")
    if isinstance(phones, list):
        for entry in phones:
            if isinstance(entry, Mapping):
                number = entry.get("PhoneNumber") or entry.get("phone_number")
                if number:
                    return str(number)
    phone = record.get("Phone") or record.get("phone")
    if phone:
        return str(phone)
    return None


def _extract_contact_id_from_invoice(record: Mapping[str, Any]) -> str | None:
    contact = record.get("Contact") or record.get("contact")
    if isinstance(contact, Mapping):
        contact_id = contact.get("ContactID") or contact.get("contact_id")
        if contact_id:
            return str(contact_id)
    return None


def _extract_contact_name_from_invoice(record: Mapping[str, Any]) -> str | None:
    contact = record.get("Contact") or record.get("contact")
    if isinstance(contact, Mapping):
        name = contact.get("Name") or contact.get("name")
        if name:
            return str(name)
    return None


def _extract_contact_id(record: Mapping[str, Any]) -> str:
    for key in ("ContactID", "contact_id", "id", "SupplierID", "supplier_id"):
        value = record.get(key)
        if value is None:
            continue
        value_str = str(value).strip()
        if value_str:
            return value_str
    fingerprint = json.dumps(record, sort_keys=True, default=str).encode("utf-8")
    return f"contact:{sha1(fingerprint).hexdigest()[:12]}"


def _extract_invoice_id(record: Mapping[str, Any]) -> str:
    for key in ("InvoiceID", "invoice_id", "id"):
        value = record.get(key)
        if value is None:
            continue
        value_str = str(value).strip()
        if value_str:
            return value_str
    fingerprint = json.dumps(record, sort_keys=True, default=str).encode("utf-8")
    return f"invoice:{sha1(fingerprint).hexdigest()[:12]}"


def _extract_line_items(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    for key in ("LineItems", "line_items", "LineItem", "line_item"):
        value = record.get(key)
        if isinstance(value, list):
            return [_coerce_record(item) for item in value]
    return []


def _build_line_id(bill_id: str, line_index: int, line_item: Mapping[str, Any]) -> str:
    description = _coerce_str(line_item.get("Description") or line_item.get("description"))
    if description:
        fingerprint = f"{bill_id}|{line_index}|{description}"
    else:
        line_amount = line_item.get("LineAmount")
        if line_amount is None:
            line_amount = line_item.get("line_amount")
        fingerprint = f"{bill_id}|{line_index}|{line_amount}"
    return sha1(fingerprint.encode("utf-8")).hexdigest()


def _is_ap_bill(record: Mapping[str, Any]) -> bool:
    invoice_type = record.get("Type") or record.get("type")
    if invoice_type is None:
        return True
    return str(invoice_type).upper() == "ACCPAY"


def _bill_in_window(record: Mapping[str, Any], start_date: date, end_date: date) -> bool:
    bill_date = _parse_xero_date(record.get("Date") or record.get("bill_date"))
    if bill_date is None:
        updated_at = _parse_xero_datetime(record.get("UpdatedDateUTC") or record.get("updated_at"))
        if updated_at is None:
            return True
        bill_date = updated_at.date()
    return start_date <= bill_date <= end_date


def _parse_xero_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        if value.startswith("/Date("):
            parsed = _parse_xero_epoch(value)
            return parsed.date() if parsed else None
        try:
            return date.fromisoformat(value.split("T")[0])
        except ValueError:
            return None
    return None


def _parse_xero_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, str):
        if value.startswith("/Date("):
            return _parse_xero_epoch(value)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _parse_xero_epoch(value: str) -> datetime | None:
    match = re.search(r"/Date\\((?P<epoch>-?\\d+)", value)
    if not match:
        return None
    try:
        epoch_ms = int(match.group("epoch"))
    except ValueError:
        return None
    return datetime.fromtimestamp(epoch_ms / 1000.0, tz=timezone.utc)


def _call_report_with_window(
    method: Any,
    xero_tenant_id: str,
    start_date: date,
    end_date: date,
) -> Any:
    try:
        sig = inspect.signature(method)
        params = sig.parameters
    except (TypeError, ValueError):  # pragma: no cover - fallback
        return method(xero_tenant_id)
    kwargs: dict[str, Any] = {}
    if "from_date" in params and "to_date" in params:
        kwargs["from_date"] = start_date
        kwargs["to_date"] = end_date
    elif "date" in params:
        kwargs["date"] = end_date
    return method(xero_tenant_id, **kwargs)


def _coerce_payload(payload: Any) -> Mapping[str, Any]:
    if payload is None:
        return {}
    if isinstance(payload, Mapping):
        return dict(payload)
    to_dict = getattr(payload, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
        return {"records": [_coerce_record(item) for item in payload]}
    return {"value": payload}


def _coerce_record(record: Any) -> Mapping[str, Any]:
    if isinstance(record, Mapping):
        return dict(record)
    to_dict = getattr(record, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    if hasattr(record, "__dict__"):
        return dict(vars(record))
    return {"value": record}


def _extract_records(payload: Mapping[str, Any], *, keys: Sequence[str]) -> list[Mapping[str, Any]]:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return [_coerce_record(item) for item in value]
    records = payload.get("records")
    if isinstance(records, list):
        return [_coerce_record(item) for item in records]
    return []


def _extract_first_report(payload: Mapping[str, Any]) -> Mapping[str, Any] | None:
    reports = _extract_records(payload, keys=("Reports", "reports"))
    if reports:
        return reports[0]
    report = payload.get("Report") or payload.get("report")
    if isinstance(report, Mapping):
        return dict(report)
    return None


def _resolve_report_snapshot_meta(
    *,
    report: Mapping[str, Any],
    fallback_start: date,
    fallback_end: date,
    captured_at: datetime,
    snapshot_type: str,
) -> XeroReportSnapshotMeta:
    report_date = _parse_xero_date(report.get("ReportDate") or report.get("report_date"))
    period_end = report_date or fallback_end or captured_at.date()
    period_start = report_date or fallback_start or period_end
    as_of = _parse_xero_datetime(
        report.get("UpdatedDateUTC")
        or report.get("updated_at")
        or report.get("ReportDateUTC")
        or report.get("report_date_utc")
    )
    resolved_as_of = as_of or captured_at
    snapshot_id = _extract_report_id(report, fallback=f"{snapshot_type}:{period_end}")
    return XeroReportSnapshotMeta(
        snapshot_id=snapshot_id,
        snapshot_type=snapshot_type,
        period_start=period_start,
        period_end=period_end,
        as_of=resolved_as_of,
    )


def _extract_report_id(report: Mapping[str, Any], *, fallback: str) -> str:
    for key in ("ReportID", "report_id", "ReportId", "reportId"):
        value = report.get(key)
        if value:
            return str(value)
    name = report.get("ReportName") or report.get("report_name")
    if name:
        return str(name)
    fingerprint = json.dumps(report, sort_keys=True, default=str).encode("utf-8")
    digest = sha1(fingerprint).hexdigest()[:12]
    return f"{fallback}:{digest}"


def _build_ledger_snapshot_index_row(
    *,
    tenant_id: str,
    snapshot_id: str,
    snapshot_type: str,
    period_start: date,
    period_end: date,
    as_of: datetime,
    raw_gcs_uri: str,
) -> dict[str, Any]:
    record_id = f"{snapshot_type}:{period_end.isoformat()}"
    idempotency_key = _build_idempotency_key(
        tenant_id=tenant_id,
        entity="ledger_snapshot",
        record_id=record_id,
        updated_at=as_of,
    )
    return {
        "tenant_id": tenant_id,
        "snapshot_id": snapshot_id,
        "snapshot_type": snapshot_type,
        "period_start": period_start,
        "period_end": period_end,
        "as_of": as_of,
        "raw_gcs_uri": raw_gcs_uri,
        "idempotency_key": idempotency_key,
    }


def _extract_bank_balance_rows(
    *,
    report: Mapping[str, Any],
    tenant_id: str,
    snapshot_id: str,
    as_of: datetime,
    raw_gcs_uri: str,
    snapshot_type: str,
    source_system: str,
) -> list[dict[str, Any]]:
    report_currency = _extract_report_currency(report)
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(_iter_report_rows(_extract_report_rows(report))):
        cells = _extract_row_cells(row)
        if not cells:
            continue
        account_id = _extract_account_id(row, cells)
        account_name = _extract_account_name(row, cells)
        balance = _extract_balance_from_cells(cells)
        if balance is None:
            continue
        if not account_id and not account_name:
            continue
        if not account_id:
            account_id = _build_fallback_account_id(
                snapshot_id=snapshot_id,
                account_name=account_name,
                row_index=index,
            )
        currency = _extract_currency(row, cells) or report_currency
        balance_native = balance
        balance_gbp = balance if not currency or str(currency).upper() == "GBP" else None
        rows.append(
            {
                "tenant_id": tenant_id,
                "account_id": account_id,
                "account_name": account_name,
                "currency": currency,
                "as_of": as_of,
                "balance_gbp": balance_gbp,
                "balance_native": balance_native,
                "source_system": source_system,
                "source_record_id": f"{snapshot_type}:{snapshot_id}:{account_id}",
                "raw_gcs_uri": raw_gcs_uri,
                "evidence_link": raw_gcs_uri,
                "computed_at": as_of,
            }
        )
    return rows


def _extract_report_rows(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    rows = report.get("Rows") or report.get("rows")
    if isinstance(rows, list):
        return [_coerce_record(item) for item in rows]
    return []


def _iter_report_rows(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    flattened: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        row_type = str(row.get("RowType") or row.get("row_type") or "").lower()
        if row_type in {"row", "summaryrow"}:
            flattened.append(row)
        nested = row.get("Rows") or row.get("rows")
        if isinstance(nested, list):
            flattened.extend(_iter_report_rows([_coerce_record(item) for item in nested]))
    return flattened


def _extract_row_cells(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    cells = row.get("Cells") or row.get("cells")
    if isinstance(cells, list):
        return [_coerce_record(cell) for cell in cells]
    return []


def _extract_account_id(row: Mapping[str, Any], cells: Sequence[Mapping[str, Any]]) -> str | None:
    field_names = ("accountid", "account_id", "accountId", "AccountID", "bankaccountid")
    account_id = _extract_attribute_value(row, field_names)
    if account_id:
        return account_id
    for cell in cells:
        account_id = _extract_attribute_value(cell, field_names)
        if account_id:
            return account_id
    return None


def _extract_account_name(row: Mapping[str, Any], cells: Sequence[Mapping[str, Any]]) -> str | None:
    title = _coerce_str(row.get("Title") or row.get("title"))
    if title:
        return title
    for cell in cells:
        value = _extract_cell_value(cell)
        if value:
            return value
    return None


def _extract_currency(row: Mapping[str, Any], cells: Sequence[Mapping[str, Any]]) -> str | None:
    field_names = ("currency", "currencycode", "CurrencyCode")
    currency = _extract_attribute_value(row, field_names)
    if currency:
        return currency
    for cell in cells:
        currency = _extract_attribute_value(cell, field_names)
        if currency:
            return currency
    return None


def _extract_report_currency(report: Mapping[str, Any]) -> str | None:
    field_names = ("currency", "currencycode", "CurrencyCode")
    currency = _extract_attribute_value(report, field_names)
    if currency:
        return currency
    titles = report.get("ReportTitles") or report.get("report_titles")
    if isinstance(titles, list):
        for title in titles:
            if isinstance(title, str) and "GBP" in title.upper():
                return "GBP"
    return None


def _extract_cell_value(cell: Mapping[str, Any]) -> str | None:
    return _coerce_str(cell.get("Value") or cell.get("value"))


def _extract_balance_from_cells(cells: Sequence[Mapping[str, Any]]) -> float | None:
    for cell in reversed(cells):
        amount = _parse_numeric(cell.get("Value") or cell.get("value"))
        if amount is not None:
            return amount
    return None


def _parse_numeric(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned or cleaned in {"-", "—"}:
            return None
        negative = cleaned.startswith("(") and cleaned.endswith(")")
        cleaned = cleaned.strip("()")
        cleaned = cleaned.replace(",", "")
        cleaned = re.sub(r"[^0-9\\.-]", "", cleaned)
        if not cleaned or cleaned in {"-", "."}:
            return None
        try:
            parsed = float(cleaned)
        except ValueError:
            return None
        return -parsed if negative else parsed
    return None


def _extract_attribute_value(
    container: Mapping[str, Any], field_names: Sequence[str]
) -> str | None:
    value = _extract_field_value(container, field_names)
    if value:
        return value
    attrs = container.get("Attributes") or container.get("attributes")
    if isinstance(attrs, list):
        for attr in attrs:
            if not isinstance(attr, Mapping):
                continue
            name = attr.get("Name") or attr.get("name")
            if not name:
                continue
            if _normalize_key(str(name)) in _normalize_key_set(field_names):
                attr_value = attr.get("Value") or attr.get("value")
                if attr_value is not None:
                    return _coerce_str(attr_value)
    return None


def _extract_field_value(container: Mapping[str, Any], field_names: Sequence[str]) -> str | None:
    if not container:
        return None
    normalized = _normalize_key_set(field_names)
    for key, value in container.items():
        if _normalize_key(str(key)) in normalized and value is not None:
            return _coerce_str(value)
    return None


def _normalize_key(key: str) -> str:
    return key.replace("_", "").replace(" ", "").lower()


def _normalize_key_set(keys: Sequence[str]) -> set[str]:
    return {_normalize_key(key) for key in keys}


def _build_fallback_account_id(
    *, snapshot_id: str, account_name: str | None, row_index: int
) -> str:
    seed = account_name or f"{snapshot_id}:{row_index}"
    digest = sha1(seed.encode("utf-8")).hexdigest()[:12]
    return f"bank:{digest}"


def _subtract_months(target: date, months: int) -> date:
    year = target.year
    month = target.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(target.day, _days_in_month(year, month))
    return date(year, month, day)


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    return (next_month - date(year, month, 1)).days


def _clean_required(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"Missing {field_name}")
    return cleaned


def _coerce_str(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _coerce_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return None


__all__ = [
    "DEFAULT_RAW_BUCKET",
    "DEFAULT_RAW_BUCKET_ENV",
    "XeroApiBackfillClient",
    "XeroBackfillClient",
    "XeroBackfillPayload",
    "XeroReportPayload",
    "XeroBackfillRunResult",
    "XeroBackfillService",
    "XeroBackfillWindow",
    "XeroIndexStore",
    "BigQueryXeroIndexStore",
    "InMemoryXeroBackfillClient",
    "InMemoryXeroIndexStore",
    "build_xero_raw_object_path",
    "build_xero_raw_prefix",
    "resolve_xero_backfill_window",
]
