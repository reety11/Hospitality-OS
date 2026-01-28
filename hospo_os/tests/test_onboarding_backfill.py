from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.backfill import (
    BackfillRunner,
    BackfillWindow,
    ConnectorBackfillPayload,
    InMemoryBackfillWatermarkStore,
    InMemoryCanonicalStore,
    InMemoryConnectorBackfillClient,
    build_backfill_idempotency_key,
    build_backfill_object_path,
    canonical_merge_statements,
    resolve_backfill_windows,
)
from hospo_os.storage.gcs import InMemoryGcsClient


def test_resolve_backfill_windows_from_config() -> None:
    onboarding_config = {
        "backfill": {
            "opentable_days": 30,
            "toast_days": 14,
            "xero_months": 2,
        }
    }
    now = datetime(2026, 1, 28, tzinfo=timezone.utc)

    windows = resolve_backfill_windows(onboarding_config, now_utc=now)

    assert windows["opentable"].start_date == date(2025, 12, 30)
    assert windows["opentable"].end_date == date(2026, 1, 28)
    assert windows["toast"].start_date == date(2026, 1, 15)
    assert windows["toast"].end_date == date(2026, 1, 28)
    assert windows["xero"].start_date == date(2025, 11, 28)
    assert windows["xero"].end_date == date(2026, 1, 28)


def test_backfill_runner_stores_raw_payload_and_logs() -> None:
    backfill_client = InMemoryConnectorBackfillClient()
    payload = ConnectorBackfillPayload(
        records=(
            {"record_id": "r1", "record_date": "2026-01-20", "covers": 4},
            {"record_id": "r2", "record_date": "2026-01-21", "covers": 2},
        )
    )
    window = BackfillWindow(start_date=date(2026, 1, 1), end_date=date(2026, 1, 28))
    backfill_client.seed(
        connector_name="opentable",
        window_start=window.start_date,
        window_end=window.end_date,
        payload=payload,
    )
    gcs = InMemoryGcsClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    canonical_store = InMemoryCanonicalStore()
    watermark_store = InMemoryBackfillWatermarkStore()
    runner = BackfillRunner(
        backfill_client=backfill_client,
        canonical_store=canonical_store,
        watermark_store=watermark_store,
        gcs=gcs,
        raw_bucket="raw-bucket",
        audit_log=audit_log,
        event_store=event_log,
    )

    now = datetime(2026, 1, 28, tzinfo=timezone.utc)
    result = runner.run_connector_backfill(
        tenant_id="tenant-1",
        site_id="site-1",
        connector_name="opentable",
        window=window,
        now_utc=now,
    )

    object_path = build_backfill_object_path(
        tenant_id="tenant-1",
        site_id="site-1",
        connector_name="opentable",
        window=window,
    )
    stored_uri = f"gs://raw-bucket/{object_path}"
    stored = gcs.get_bytes(stored_uri)
    assert stored

    assert result.raw_gcs_uri == stored_uri
    assert len(canonical_store.list_records("reservations")) == 2

    entries = audit_log.list_all()
    assert len(entries) == 1
    assert entries[0].action == "onboarding_backfill_run"
    assert entries[0].payload["raw_gcs_uri"] == stored_uri

    events = event_log.list_all()
    assert len(events) == 1
    assert events[0].event_type == "connector.backfill.completed"
    assert events[0].payload["record_count"] == 2

    watermark = watermark_store.get(
        tenant_id="tenant-1",
        site_id="site-1",
        connector_name="opentable",
        window=window,
    )
    assert watermark is not None
    assert watermark.raw_gcs_uri == stored_uri


def test_backfill_runner_idempotent_merge_and_event() -> None:
    backfill_client = InMemoryConnectorBackfillClient()
    payload = ConnectorBackfillPayload(records=({"record_id": "x1", "record_date": "2026-01-10"},))
    window = BackfillWindow(start_date=date(2026, 1, 1), end_date=date(2026, 1, 28))
    backfill_client.seed(
        connector_name="toast",
        window_start=window.start_date,
        window_end=window.end_date,
        payload=payload,
    )
    gcs = InMemoryGcsClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    canonical_store = InMemoryCanonicalStore()
    watermark_store = InMemoryBackfillWatermarkStore()
    runner = BackfillRunner(
        backfill_client=backfill_client,
        canonical_store=canonical_store,
        watermark_store=watermark_store,
        gcs=gcs,
        raw_bucket="raw-bucket",
        audit_log=audit_log,
        event_store=event_log,
    )

    now = datetime(2026, 1, 28, tzinfo=timezone.utc)
    runner.run_connector_backfill(
        tenant_id="tenant-1",
        site_id="site-1",
        connector_name="toast",
        window=window,
        now_utc=now,
    )
    runner.run_connector_backfill(
        tenant_id="tenant-1",
        site_id="site-1",
        connector_name="toast",
        window=window,
        now_utc=now,
    )

    assert len(canonical_store.list_records("pos_sales")) == 1
    assert len(event_log.list_all()) == 1

    idempotency_key = build_backfill_idempotency_key(
        tenant_id="tenant-1",
        connector_name="toast",
        window=window,
    )
    assert event_log.list_all()[0].idempotency_key == idempotency_key


def test_canonical_merge_statements_use_primary_keys() -> None:
    statements = canonical_merge_statements("hospo_demo")
    stmt = statements["reservations"]
    assert "target.tenant_id = source.tenant_id" in stmt
    assert "target.site_id = source.site_id" in stmt
    assert "target.record_id = source.record_id" in stmt
