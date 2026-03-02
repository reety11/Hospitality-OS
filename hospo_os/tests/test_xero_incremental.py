from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.connectors.cursors import InMemoryConnectorCursorStore
from hospo_os.connectors.xero.backfill import InMemoryXeroIndexStore, XeroBackfillPayload
from hospo_os.connectors.xero.incremental import (
    XERO_ENTITY_BILLS,
    XERO_ENTITY_CONTACTS,
    InMemoryXeroIncrementalClient,
    XeroIncrementalSyncService,
)
from hospo_os.storage.gcs import InMemoryGcsClient


def _sample_contact(updated_at: str) -> dict[str, object]:
    return {
        "ContactID": "contact-1",
        "UpdatedDateUTC": updated_at,
        "IsSupplier": True,
        "IsCustomer": False,
        "Name": "Acme Supplies",
        "EmailAddress": "ap@acme.example",
        "Phones": [{"PhoneNumber": "+61 400 111 111"}],
    }


def _sample_bill(updated_at: str) -> dict[str, object]:
    return {
        "InvoiceID": "bill-1",
        "Type": "ACCPAY",
        "UpdatedDateUTC": updated_at,
        "Status": "AUTHORISED",
        "Date": "2026-01-18",
        "DueDate": "2026-02-17",
        "Contact": {"ContactID": "contact-1", "Name": "Acme Supplies"},
        "CurrencyCode": "GBP",
        "Total": 120.50,
        "AmountDue": 40.25,
        "LineItems": [
            {
                "Description": "Electricity",
                "Quantity": 1,
                "UnitAmount": 100.0,
                "AccountCode": "400",
                "TaxType": "INPUT",
                "LineAmount": 100.0,
            },
            {
                "Description": "Service fee",
                "Quantity": 1,
                "UnitAmount": 20.5,
                "AccountCode": "401",
                "TaxType": "INPUT",
                "LineAmount": 20.5,
            },
        ],
    }


def test_xero_incremental_updates_cursor_and_uses_if_modified_since() -> None:
    client = InMemoryXeroIncrementalClient()
    contact = _sample_contact("2026-01-15T10:00:00Z")
    bill = _sample_bill("2026-01-16T12:00:00Z")
    client.seed_contacts(
        if_modified_since=None,
        payload=XeroBackfillPayload(records=(contact,), raw_payload={"Contacts": [contact]}),
    )
    client.seed_bills(
        if_modified_since=None,
        payload=XeroBackfillPayload(records=(bill,), raw_payload={"Invoices": [bill]}),
    )
    index_store = InMemoryXeroIndexStore()
    cursor_store = InMemoryConnectorCursorStore()
    gcs = InMemoryGcsClient()
    service = XeroIncrementalSyncService(
        client=client,
        index_store=index_store,
        cursor_store=cursor_store,
        gcs=gcs,
        raw_bucket="raw-bucket",
        include_attachments=False,
    )

    now = datetime(2026, 1, 31, 8, 30, tzinfo=timezone.utc)
    service.run_incremental(tenant_id="tenant-1", now_utc=now)

    calls = client.list_calls()
    assert calls[0] == (XERO_ENTITY_CONTACTS, "tenant-1", None)
    assert calls[1] == (XERO_ENTITY_BILLS, "tenant-1", None)
    assert len(index_store.list_records("xero_bills")) == 1
    assert len(index_store.list_records("xero_bill_lines")) == 2

    contacts_cursor = cursor_store.get(
        tenant_id="tenant-1",
        connector_name="xero",
        site_id=None,
        entity_name=XERO_ENTITY_CONTACTS,
    )
    bills_cursor = cursor_store.get(
        tenant_id="tenant-1",
        connector_name="xero",
        site_id=None,
        entity_name=XERO_ENTITY_BILLS,
    )
    assert contacts_cursor is not None
    assert bills_cursor is not None

    updated_contact = _sample_contact("2026-01-20T09:00:00Z")
    updated_bill = _sample_bill("2026-01-21T09:15:00Z")
    client.seed_contacts(
        if_modified_since=contacts_cursor.cursor_value,
        payload=XeroBackfillPayload(
            records=(updated_contact,),
            raw_payload={"Contacts": [updated_contact]},
        ),
    )
    client.seed_bills(
        if_modified_since=bills_cursor.cursor_value,
        payload=XeroBackfillPayload(
            records=(updated_bill,),
            raw_payload={"Invoices": [updated_bill]},
        ),
    )

    later = datetime(2026, 2, 1, 9, 0, tzinfo=timezone.utc)
    service.run_incremental(tenant_id="tenant-1", now_utc=later)

    calls = client.list_calls()
    assert calls[2][0] == XERO_ENTITY_CONTACTS
    assert calls[2][2] == datetime.fromisoformat(contacts_cursor.cursor_value)
    assert calls[3][0] == XERO_ENTITY_BILLS
    assert calls[3][2] == datetime.fromisoformat(bills_cursor.cursor_value)


def test_xero_incremental_no_duplicates_on_repeat() -> None:
    contact = _sample_contact("2026-01-15T10:00:00Z")
    bill = _sample_bill("2026-01-16T12:00:00Z")
    client = InMemoryXeroIncrementalClient(
        contacts=XeroBackfillPayload(records=(contact,), raw_payload={"Contacts": [contact]}),
        bills=XeroBackfillPayload(records=(bill,), raw_payload={"Invoices": [bill]}),
    )
    index_store = InMemoryXeroIndexStore()
    cursor_store = InMemoryConnectorCursorStore()
    gcs = InMemoryGcsClient()
    service = XeroIncrementalSyncService(
        client=client,
        index_store=index_store,
        cursor_store=cursor_store,
        gcs=gcs,
        raw_bucket="raw-bucket",
    )

    now = datetime(2026, 1, 31, 8, 30, tzinfo=timezone.utc)
    service.run_incremental(tenant_id="tenant-1", now_utc=now)
    service.run_incremental(tenant_id="tenant-1", now_utc=now)

    assert len(index_store.list_records("raw_xero_contacts_index")) == 1
    assert len(index_store.list_records("raw_xero_bills_index")) == 1
    assert len(index_store.list_records("xero_bills")) == 1
    assert len(index_store.list_records("xero_bill_lines")) == 2
