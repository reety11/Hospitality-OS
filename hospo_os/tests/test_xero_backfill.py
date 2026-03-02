from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.connectors.xero.backfill import (
    InMemoryXeroBackfillClient,
    InMemoryXeroIndexStore,
    XeroBackfillPayload,
    XeroBackfillService,
    XeroBackfillWindow,
    XeroReportPayload,
)
from hospo_os.storage.gcs import InMemoryGcsClient


def _sample_contact() -> dict[str, object]:
    return {
        "ContactID": "contact-1",
        "UpdatedDateUTC": "2026-01-15T10:00:00Z",
        "IsSupplier": True,
        "IsCustomer": False,
        "Name": "Acme Supplies",
        "EmailAddress": "ap@acme.example",
        "Phones": [{"PhoneNumber": "+61 400 111 111"}],
    }


def _sample_bill() -> dict[str, object]:
    return {
        "InvoiceID": "bill-1",
        "Type": "ACCPAY",
        "UpdatedDateUTC": "2026-01-20T12:00:00Z",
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


def _sample_bank_summary_report() -> dict[str, object]:
    return {
        "ReportID": "bank-summary-1",
        "ReportName": "Bank Summary",
        "ReportDate": "2026-01-31",
        "UpdatedDateUTC": "2026-01-31T08:30:00Z",
        "CurrencyCode": "GBP",
        "Rows": [
            {
                "RowType": "Section",
                "Rows": [
                    {
                        "RowType": "Row",
                        "Cells": [
                            {
                                "Value": "Main Account",
                                "Attributes": [{"Name": "AccountID", "Value": "acc-1"}],
                            },
                            {"Value": "1,200.50"},
                        ],
                    },
                    {
                        "RowType": "Row",
                        "Cells": [
                            {
                                "Value": "Savings",
                                "Attributes": [{"Name": "AccountID", "Value": "acc-2"}],
                            },
                            {"Value": "800.00"},
                        ],
                    },
                ],
            }
        ],
    }


def test_xero_backfill_stores_raw_and_indexes() -> None:
    contacts_payload = XeroBackfillPayload(
        records=(_sample_contact(),),
        raw_payload={"Contacts": [_sample_contact()]},
    )
    bills_payload = XeroBackfillPayload(
        records=(_sample_bill(),),
        raw_payload={"Invoices": [_sample_bill()]},
    )
    report = _sample_bank_summary_report()
    bank_summary_payload = XeroReportPayload(report=report, raw_payload={"Reports": [report]})
    client = InMemoryXeroBackfillClient(
        contacts=contacts_payload,
        bills=bills_payload,
        bank_summary=bank_summary_payload,
        profit_and_loss=bank_summary_payload,
        trial_balance=bank_summary_payload,
    )
    store = InMemoryXeroIndexStore()
    gcs = InMemoryGcsClient()
    service = XeroBackfillService(
        client=client,
        index_store=store,
        gcs=gcs,
        raw_bucket="raw-bucket",
    )

    window = XeroBackfillWindow(start_date=date(2025, 2, 1), end_date=date(2026, 1, 31))
    now = datetime(2026, 1, 31, 8, 30, tzinfo=timezone.utc)
    result = service.run_backfill(tenant_id="tenant-1", window=window, now_utc=now)

    assert result.status == "success"
    assert "contacts" in result.raw_gcs_uris
    assert "bills" in result.raw_gcs_uris
    assert "bank_summary" in result.raw_gcs_uris
    assert "profit_and_loss" in result.raw_gcs_uris
    assert "trial_balance" in result.raw_gcs_uris

    contacts_uri = result.raw_gcs_uris["contacts"]
    bills_uri = result.raw_gcs_uris["bills"]
    bank_uri = result.raw_gcs_uris["bank_summary"]
    assert contacts_uri.startswith("gs://raw-bucket/tenants/tenant-1/raw/xero/contacts/2026-01-31/")
    assert bills_uri.startswith("gs://raw-bucket/tenants/tenant-1/raw/xero/bills/2026-01-31/")
    assert bank_uri.startswith("gs://raw-bucket/tenants/tenant-1/raw/xero/bank_summary/2026-01-31/")
    assert gcs.get_bytes(contacts_uri)
    assert gcs.get_bytes(bills_uri)
    assert gcs.get_bytes(bank_uri)

    assert len(store.list_records("raw_xero_contacts_index")) == 1
    assert len(store.list_records("raw_xero_bills_index")) == 1
    assert len(store.list_records("raw_xero_ledger_snapshots_index")) == 3
    bank_balances = store.list_records("bank_balance_snapshots")
    assert len(bank_balances) == 2
    xero_bills = store.list_records("xero_bills")
    xero_bill_lines = store.list_records("xero_bill_lines")
    assert len(xero_bills) == 1
    assert len(xero_bill_lines) == 2
    bill_row = xero_bills[0]
    assert bill_row["xero_bill_id"] == "bill-1"
    assert bill_row["contact_name"] == "Acme Supplies"
    assert bill_row["raw_gcs_uri"] == bills_uri
    assert bill_row["source_system"] == "xero"
    assert bill_row["source_record_id"] == "bill-1"
    assert all(line["xero_bill_id"] == "bill-1" for line in xero_bill_lines)
    assert all(line["raw_gcs_uri"] == bills_uri for line in xero_bill_lines)
    assert all(line["source_record_id"].startswith("bill-1:") for line in xero_bill_lines)
    assert len(store.list_records("raw_xero_runs")) == 1


def test_xero_backfill_idempotent_merges() -> None:
    contacts_payload = XeroBackfillPayload(
        records=(_sample_contact(),),
        raw_payload={"Contacts": [_sample_contact()]},
    )
    bills_payload = XeroBackfillPayload(
        records=(_sample_bill(),),
        raw_payload={"Invoices": [_sample_bill()]},
    )
    report = _sample_bank_summary_report()
    bank_summary_payload = XeroReportPayload(report=report, raw_payload={"Reports": [report]})
    client = InMemoryXeroBackfillClient(
        contacts=contacts_payload,
        bills=bills_payload,
        bank_summary=bank_summary_payload,
        profit_and_loss=bank_summary_payload,
        trial_balance=bank_summary_payload,
    )
    store = InMemoryXeroIndexStore()
    gcs = InMemoryGcsClient()
    service = XeroBackfillService(
        client=client,
        index_store=store,
        gcs=gcs,
        raw_bucket="raw-bucket",
    )

    window = XeroBackfillWindow(start_date=date(2025, 2, 1), end_date=date(2026, 1, 31))
    now = datetime(2026, 1, 31, 8, 30, tzinfo=timezone.utc)

    service.run_backfill(tenant_id="tenant-1", window=window, now_utc=now)
    service.run_backfill(tenant_id="tenant-1", window=window, now_utc=now)

    assert len(store.list_records("raw_xero_contacts_index")) == 1
    assert len(store.list_records("raw_xero_bills_index")) == 1
    assert len(store.list_records("raw_xero_ledger_snapshots_index")) == 3
    assert len(store.list_records("xero_bills")) == 1
    assert len(store.list_records("xero_bill_lines")) == 2
    assert len(store.list_records("bank_balance_snapshots")) == 2
