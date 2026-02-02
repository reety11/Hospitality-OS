from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.xero_connector import (
    InMemoryXeroConnector,
    XeroBankBalanceSnapshot,
    XeroLedgerSnapshot,
    XeroSnapshotIngestService,
    XeroVatReportSnapshot,
)


def test_xero_bank_balance_ingest_upserts_snapshot() -> None:
    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    snapshot = XeroBankBalanceSnapshot(
        account_id="acc-1",
        as_of=now,
        balance_gbp=1200.5,
        currency="GBP",
        source_record_id="bal-1",
        evidence_link="xero://bank/acc-1/bal-1",
    )
    connector = InMemoryXeroConnector(bank_balances=[snapshot])
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    service = XeroSnapshotIngestService(bq=bq)

    outcomes = service.ingest_bank_balance_snapshots(tenant_id="tenant-1", connector=connector)

    assert len(outcomes) == 1
    assert outcomes[0].status == "upserted"
    assert outcomes[0].source_record_id == "bal-1"
    assert connector.list_bank_balance_calls() == [("tenant-1", None)]

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "bank_balance_snapshots" in record.sql
    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["account_id"] == "acc-1"
    assert params["balance_gbp"] == 1200.5
    assert params["source_record_id"] == "bal-1"
    assert params["source_system"] == "xero"
    assert params["evidence_link"] == "xero://bank/acc-1/bal-1"


def test_xero_vat_snapshot_ingest_upserts_snapshot() -> None:
    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    snapshot = XeroVatReportSnapshot(
        vat_period_id="2025-Q1",
        as_of=now,
        net_vat_position_gbp=980.25,
        evidence_link="xero://vat/2025-Q1",
        source_record_id="vat-1",
        payload_json={"box1": 1200.0},
    )
    connector = InMemoryXeroConnector(vat_snapshot=snapshot)
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    service = XeroSnapshotIngestService(bq=bq)

    outcome = service.ingest_vat_snapshot(
        tenant_id="tenant-1",
        vat_period_id="2025-Q1",
        connector=connector,
    )

    assert outcome.status == "upserted"
    assert outcome.source_record_id == "vat-1"
    assert connector.list_vat_calls() == [("tenant-1", "2025-Q1", None)]

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "vat_snapshots" in record.sql
    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["vat_period_id"] == "2025-Q1"
    assert params["source_record_id"] == "vat-1"
    assert params["snapshot_source"] == "xero"
    assert params["evidence_link"] == "xero://vat/2025-Q1"


def test_xero_ledger_snapshot_ingest_upserts_snapshot() -> None:
    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    snapshot = XeroLedgerSnapshot(
        record_id="ledger-1",
        record_date=date(2026, 1, 31),
        raw_gcs_uri="gs://hospo-vc-demo/xero/ledger-1.json",
        payload_json={"entries": 4},
        site_id="site-1",
    )
    connector = InMemoryXeroConnector(ledger_snapshots=[snapshot])
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    service = XeroSnapshotIngestService(bq=bq)

    outcomes = service.ingest_ledger_snapshots(
        tenant_id="tenant-1",
        connector=connector,
        now=now,
    )

    assert len(outcomes) == 1
    assert outcomes[0].record_id == "ledger-1"
    assert connector.list_ledger_calls() == [("tenant-1", None, None)]

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "ledger_snapshots" in record.sql
    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["record_id"] == "ledger-1"
    assert params["raw_gcs_uri"] == "gs://hospo-vc-demo/xero/ledger-1.json"
    assert params["connector_name"] == "xero"
    assert params["site_id"] == "site-1"
    assert params["captured_at"] == now
