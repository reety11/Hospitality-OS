from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha1
from typing import Any, Mapping, Sequence
from uuid import uuid4

from hospo_os.connectors.xero.bq import (
    RAW_XERO_BILLS_INDEX_TABLE,
    RAW_XERO_CONTACTS_INDEX_TABLE,
    RAW_XERO_RUNS_TABLE,
    XERO_BILL_LINES_TABLE,
    XERO_BILLS_TABLE,
)
from hospo_os.connectors.xero.oauth import XeroOAuthSettings, build_xero_accounting_client
from hospo_os.connectors.xero.retry import call_with_retry
from hospo_os.storage import BigQueryAdapter
from hospo_os.storage.gcs import GcsClient, GcsObject

DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_RAW_BUCKET = "hospo-raw"
DEFAULT_XERO_SOURCE_SYSTEM = "xero"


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
class XeroBackfillRunResult:
    tenant_id: str
    run_id: str
    window: XeroBackfillWindow
    raw_gcs_uris: Mapping[str, str]
    counts: Mapping[str, int]
    status: str
    started_at: datetime
    finished_at: datetime


class XeroBackfillClient:
    def fetch_contacts(self, *, tenant_id: str) -> XeroBackfillPayload:
        raise NotImplementedError

    def fetch_bills(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroBackfillPayload:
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


class InMemoryXeroBackfillClient(XeroBackfillClient):
    def __init__(
        self,
        *,
        contacts: XeroBackfillPayload | None = None,
        bills: XeroBackfillPayload | None = None,
    ) -> None:
        self._contacts = contacts or XeroBackfillPayload(records=())
        self._bills = bills or XeroBackfillPayload(records=())
        self._calls: list[tuple[str, str, date | None, date | None]] = []

    def fetch_contacts(self, *, tenant_id: str) -> XeroBackfillPayload:
        self._calls.append(("contacts", tenant_id, None, None))
        return self._contacts

    def fetch_bills(
        self, *, tenant_id: str, start_date: date, end_date: date
    ) -> XeroBackfillPayload:
        self._calls.append(("bills", tenant_id, start_date, end_date))
        return self._bills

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


class InMemoryXeroIndexStore(XeroIndexStore):
    def __init__(self) -> None:
        self._tables: dict[str, dict[tuple[Any, ...], Mapping[str, Any]]] = {
            RAW_XERO_RUNS_TABLE.name: {},
            RAW_XERO_CONTACTS_INDEX_TABLE.name: {},
            RAW_XERO_BILLS_INDEX_TABLE.name: {},
            XERO_BILLS_TABLE.name: {},
            XERO_BILL_LINES_TABLE.name: {},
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
    ) -> None:
        self._client = client
        self._index_store = index_store
        self._gcs = gcs
        self._raw_bucket = raw_bucket or os.environ.get(DEFAULT_RAW_BUCKET_ENV, DEFAULT_RAW_BUCKET)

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

        try:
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
                index_row = _build_bill_index_row(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=bills_obj.gs_uri,
                )
                if index_row is None:
                    continue
                self._index_store.upsert_bills_index(tenant_id=cleaned_tenant, record=index_row)
                bill_row = _build_xero_bill_row(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=bills_obj.gs_uri,
                )
                if bill_row is None:
                    continue
                self._index_store.upsert_xero_bill(tenant_id=cleaned_tenant, record=bill_row)
                for line_row in _build_xero_bill_line_rows(
                    tenant_id=cleaned_tenant,
                    record=record,
                    raw_gcs_uri=bills_obj.gs_uri,
                    bill_id=bill_row["xero_bill_id"],
                ):
                    self._index_store.upsert_xero_bill_line(
                        tenant_id=cleaned_tenant, record=line_row
                    )
        except Exception as exc:  # pragma: no cover - defensive logging
            status = "failed"
            error_summary = str(exc)
            raise
        finally:
            finished_at = datetime.now(timezone.utc)
            metrics = {
                "counts": dict(counts),
                "raw_gcs_uris": dict(raw_gcs_uris),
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
