from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from hospo_os.cadence_engine.booking_pace import (
    BookingSnapshotRecord,
    InMemoryBookingSnapshotStore,
    InMemoryBookingSource,
    ServiceBookingSummary,
    get_booking_pace_projection,
    run_booking_pace_snapshot,
)
from hospo_os.storage.gcs import InMemoryGcsClient


def _cadence_config(*, min_history_weeks: int = 3, fallback_mode: str = "baseline_only") -> dict:
    return {
        "forecasting": {
            "booking_pace": {
                "enabled": True,
                "snapshot_time_local": "06:00",
                "horizon_days": 14,
                "pace_lookback_weeks": 12,
                "min_history_weeks": min_history_weeks,
                "fallback_mode": fallback_mode,
            }
        }
    }


def _snapshot(
    *,
    service_date: date,
    snapshot_date: date,
    booked_covers: int,
    booked_count: int,
) -> BookingSnapshotRecord:
    return BookingSnapshotRecord(
        tenant_id="tenant-1",
        site_id="site-1",
        snapshot_date=snapshot_date,
        service_date=service_date,
        service_name="dinner",
        booked_covers=booked_covers,
        booked_count=booked_count,
        source="opentable",
        raw_gcs_uri="gs://raw/bookings.json",
    )


def test_booking_pace_projection_sufficient_history() -> None:
    store = InMemoryBookingSnapshotStore()
    base_date = date(2026, 1, 1)
    finals = [100, 120, 110]
    for idx, final in enumerate(finals):
        service_date = base_date + timedelta(days=7 * idx)
        store.upsert(
            _snapshot(
                service_date=service_date,
                snapshot_date=service_date - timedelta(days=7),
                booked_covers=int(final * 0.6),
                booked_count=30,
            )
        )
        store.upsert(
            _snapshot(
                service_date=service_date,
                snapshot_date=service_date,
                booked_covers=final,
                booked_count=50,
            )
        )

    target_date = base_date + timedelta(days=21)
    store.upsert(
        _snapshot(
            service_date=target_date,
            snapshot_date=target_date - timedelta(days=7),
            booked_covers=72,
            booked_count=32,
        )
    )

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config(min_history_weeks=3)

    projection = get_booking_pace_projection(
        tenant_id="tenant-1",
        site_id="site-1",
        service_date=target_date,
        service_name="dinner",
        snapshot_store=store,
        cadence_config_provider=cadence_config_provider,
    )

    assert projection is not None
    assert projection.booked_so_far == 72
    assert projection.expected_final == 120
    assert projection.confidence == 1.0
    assert projection.fallback_used is False


def test_booking_pace_projection_insufficient_history_fallback() -> None:
    store = InMemoryBookingSnapshotStore()
    service_date = date(2026, 1, 1)
    store.upsert(
        _snapshot(
            service_date=service_date,
            snapshot_date=service_date - timedelta(days=7),
            booked_covers=50,
            booked_count=20,
        )
    )
    store.upsert(
        _snapshot(
            service_date=service_date,
            snapshot_date=service_date,
            booked_covers=100,
            booked_count=40,
        )
    )

    target_date = date(2026, 1, 15)
    store.upsert(
        _snapshot(
            service_date=target_date,
            snapshot_date=target_date - timedelta(days=7),
            booked_covers=40,
            booked_count=18,
        )
    )

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config(min_history_weeks=3, fallback_mode="baseline_only")

    projection = get_booking_pace_projection(
        tenant_id="tenant-1",
        site_id="site-1",
        service_date=target_date,
        service_name="dinner",
        snapshot_store=store,
        cadence_config_provider=cadence_config_provider,
    )

    assert projection is not None
    assert projection.booked_so_far == 40
    assert projection.expected_final is None
    assert projection.confidence == 0.0
    assert projection.fallback_used is True


def test_booking_pace_snapshot_writes_records_and_raw_gcs() -> None:
    booking_source = InMemoryBookingSource(
        [
            ServiceBookingSummary(
                service_date=date(2026, 1, 10),
                service_name="dinner",
                booked_covers=80,
                booked_count=40,
                source="opentable",
                payload={"source_id": "abc"},
            ),
            ServiceBookingSummary(
                service_date=date(2026, 1, 11),
                service_name="dinner",
                booked_covers=90,
                booked_count=45,
                source="opentable",
                payload={"source_id": "def"},
            ),
        ]
    )
    store = InMemoryBookingSnapshotStore()
    gcs = InMemoryGcsClient()

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config(min_history_weeks=3)

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return {"timezone": "UTC"}

    run = run_booking_pace_snapshot(
        tenant_id="tenant-1",
        site_id="site-1",
        booking_source=booking_source,
        snapshot_store=store,
        gcs=gcs,
        raw_bucket="hospo-raw",
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=datetime(2026, 1, 9, 6, 0, tzinfo=timezone.utc),
        run_id="run-1",
    )

    assert run is not None
    assert len(run.records) == 2
    raw_payload = gcs.get_bytes(run.raw_gcs_uri)
    assert b"source_id" in raw_payload
