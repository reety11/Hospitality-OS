from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo

from hospo_os.action_hub.config import get_effective_config
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.storage.gcs import GcsClient, GcsObject

BOOKING_SOURCE_OPENTABLE = "opentable"
DEFAULT_RAW_BUCKET = "hospo-raw"


@dataclass(frozen=True)
class ServiceBookingSummary:
    service_date: date
    service_name: str
    booked_covers: int
    booked_count: int
    source: str = BOOKING_SOURCE_OPENTABLE
    payload: Mapping[str, Any] | None = None


class BookingSource:
    def fetch_service_summaries(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date,
        end_date: date,
    ) -> list[ServiceBookingSummary]:
        raise NotImplementedError


class InMemoryBookingSource(BookingSource):
    def __init__(self, summaries: Iterable[ServiceBookingSummary] | None = None) -> None:
        self._summaries = list(summaries or [])

    def seed(self, summary: ServiceBookingSummary) -> None:
        self._summaries.append(summary)

    def fetch_service_summaries(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date,
        end_date: date,
    ) -> list[ServiceBookingSummary]:
        return [
            summary for summary in self._summaries if start_date <= summary.service_date <= end_date
        ]


@dataclass(frozen=True)
class BookingSnapshotRecord:
    tenant_id: str
    site_id: str
    snapshot_date: date
    service_date: date
    service_name: str
    booked_covers: int
    booked_count: int
    source: str
    raw_gcs_uri: str


class BookingSnapshotStore:
    def upsert(self, record: BookingSnapshotRecord) -> BookingSnapshotRecord:
        raise NotImplementedError

    def list_all(self) -> list[BookingSnapshotRecord]:
        raise NotImplementedError

    def list_for_site(self, tenant_id: str, site_id: str) -> list[BookingSnapshotRecord]:
        raise NotImplementedError


class InMemoryBookingSnapshotStore(BookingSnapshotStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, date, date, str], BookingSnapshotRecord] = {}

    def upsert(self, record: BookingSnapshotRecord) -> BookingSnapshotRecord:
        key = (
            record.tenant_id,
            record.site_id,
            record.snapshot_date,
            record.service_date,
            record.service_name,
        )
        self._records[key] = record
        return record

    def list_all(self) -> list[BookingSnapshotRecord]:
        return list(self._records.values())

    def list_for_site(self, tenant_id: str, site_id: str) -> list[BookingSnapshotRecord]:
        return [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id and record.site_id == site_id
        ]


@dataclass(frozen=True)
class BookingPaceSnapshotRun:
    snapshot_date: date
    raw_gcs_uri: str
    records: tuple[BookingSnapshotRecord, ...]


@dataclass(frozen=True)
class PaceCurvePoint:
    days_out: int
    ratio: float
    sample_size: int
    coverage: float


@dataclass(frozen=True)
class PaceCurve:
    service_name: str
    as_of_date: date
    points: dict[int, PaceCurvePoint]
    history_count: int


@dataclass(frozen=True)
class BookingPaceProjection:
    service_date: date
    service_name: str
    booked_so_far: int
    expected_final: int | None
    confidence: float
    coverage: float
    history_count: int
    days_out: int
    fallback_used: bool


def run_booking_pace_snapshot(
    *,
    tenant_id: str,
    site_id: str,
    booking_source: BookingSource,
    snapshot_store: BookingSnapshotStore,
    gcs: GcsClient,
    raw_bucket: str = DEFAULT_RAW_BUCKET,
    cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    effective_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    audit_log: AuditLogStore | None = None,
    now_utc: datetime | None = None,
    run_id: str | None = None,
) -> BookingPaceSnapshotRun | None:
    now = now_utc or datetime.now(timezone.utc)
    cadence_config = _resolve_cadence_config(tenant_id, site_id, cadence_config_provider)
    booking_pace = _resolve_booking_pace_config(cadence_config)
    if not booking_pace.get("enabled", True):
        return None

    effective_config = _resolve_effective_config(tenant_id, site_id, effective_config_provider)
    tz = _resolve_timezone(effective_config)
    snapshot_date = now.astimezone(tz).date()
    horizon_days = _int(booking_pace.get("horizon_days"), 14)
    if horizon_days <= 0:
        return None
    start_date = snapshot_date
    end_date = snapshot_date + timedelta(days=horizon_days - 1)

    try:
        summaries = booking_source.fetch_service_summaries(
            tenant_id=tenant_id,
            site_id=site_id,
            start_date=start_date,
            end_date=end_date,
        )

        payload = _build_snapshot_payload(
            tenant_id=tenant_id,
            site_id=site_id,
            snapshot_date=snapshot_date,
            start_date=start_date,
            end_date=end_date,
            summaries=summaries,
            captured_at=now,
        )
        object_path = _build_booking_snapshot_object_path(
            tenant_id=tenant_id,
            site_id=site_id,
            snapshot_date=snapshot_date,
            captured_at=now,
            run_id=run_id,
        )
        uploaded = _store_snapshot_payload(
            gcs=gcs,
            bucket=raw_bucket,
            object_path=object_path,
            payload=payload,
        )

        records: list[BookingSnapshotRecord] = []
        for summary in summaries:
            record = BookingSnapshotRecord(
                tenant_id=tenant_id,
                site_id=site_id,
                snapshot_date=snapshot_date,
                service_date=summary.service_date,
                service_name=summary.service_name,
                booked_covers=summary.booked_covers,
                booked_count=summary.booked_count,
                source=summary.source,
                raw_gcs_uri=uploaded.gs_uri,
            )
            snapshot_store.upsert(record)
            records.append(record)
    except Exception as exc:  # pragma: no cover - defensive logging
        _log_booking_snapshot_run(
            audit_log=audit_log,
            tenant_id=tenant_id,
            site_id=site_id,
            status="failed",
            message=str(exc),
            now=now,
            payload={
                "snapshot_date": snapshot_date.isoformat(),
                "run_id": run_id,
            },
        )
        raise

    _log_booking_snapshot_run(
        audit_log=audit_log,
        tenant_id=tenant_id,
        site_id=site_id,
        status="success",
        message=None,
        now=now,
        payload={
            "snapshot_date": snapshot_date.isoformat(),
            "run_id": run_id,
            "record_count": len(records),
            "raw_gcs_uri": uploaded.gs_uri,
        },
    )

    return BookingPaceSnapshotRun(
        snapshot_date=snapshot_date,
        raw_gcs_uri=uploaded.gs_uri,
        records=tuple(records),
    )


def _log_booking_snapshot_run(
    *,
    audit_log: AuditLogStore | None,
    tenant_id: str,
    site_id: str,
    status: str,
    message: str | None,
    now: datetime,
    payload: Mapping[str, Any] | None = None,
) -> None:
    if audit_log is None:
        return
    entry = AuditLogEntry(
        tenant_id=tenant_id,
        site_id=site_id,
        actor_id=None,
        action="cadence_booking_snapshot_run",
        status=status,
        message=message,
        created_at=now,
        payload=dict(payload or {}),
    )
    audit_log.log(entry)


def compute_pace_curve(
    snapshots: Iterable[BookingSnapshotRecord],
    *,
    service_name: str,
    as_of_date: date,
    lookback_weeks: int,
    min_history_weeks: int,
) -> PaceCurve:
    cutoff = as_of_date - timedelta(weeks=lookback_weeks)
    history_snapshots = [
        snapshot
        for snapshot in snapshots
        if snapshot.service_name == service_name
        and snapshot.service_date < as_of_date
        and snapshot.service_date >= cutoff
    ]
    by_service_date: dict[date, list[BookingSnapshotRecord]] = {}
    for snapshot in history_snapshots:
        by_service_date.setdefault(snapshot.service_date, []).append(snapshot)

    ratios_by_days_out: dict[int, list[float]] = {}
    history_count = 0
    for service_date, service_snapshots in by_service_date.items():
        final_snapshot = _final_snapshot_for_service(service_snapshots, service_date)
        if not final_snapshot or final_snapshot.booked_covers <= 0:
            continue
        history_count += 1
        for snapshot in service_snapshots:
            days_out = (service_date - snapshot.snapshot_date).days
            if days_out < 0:
                continue
            ratio = snapshot.booked_covers / final_snapshot.booked_covers
            ratios_by_days_out.setdefault(days_out, []).append(ratio)

    points: dict[int, PaceCurvePoint] = {}
    for days_out, ratios in ratios_by_days_out.items():
        sample_size = len(ratios)
        coverage = _coverage(sample_size, min_history_weeks)
        points[days_out] = PaceCurvePoint(
            days_out=days_out,
            ratio=mean(ratios),
            sample_size=sample_size,
            coverage=coverage,
        )

    return PaceCurve(
        service_name=service_name,
        as_of_date=as_of_date,
        points=points,
        history_count=history_count,
    )


def get_booking_pace_projection(
    *,
    tenant_id: str,
    site_id: str,
    service_date: date,
    service_name: str,
    snapshot_store: BookingSnapshotStore,
    cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    as_of_date: date | None = None,
) -> BookingPaceProjection | None:
    snapshots = snapshot_store.list_for_site(tenant_id, site_id)
    if not snapshots:
        return None
    cadence_config = _resolve_cadence_config(tenant_id, site_id, cadence_config_provider)
    booking_pace = _resolve_booking_pace_config(cadence_config)
    lookback_weeks = _int(booking_pace.get("pace_lookback_weeks"), 12)
    min_history_weeks = _int(booking_pace.get("min_history_weeks"), 6)
    fallback_mode = str(booking_pace.get("fallback_mode") or "baseline_only")

    return _project_booking_pace(
        snapshots=snapshots,
        service_date=service_date,
        service_name=service_name,
        lookback_weeks=lookback_weeks,
        min_history_weeks=min_history_weeks,
        fallback_mode=fallback_mode,
        as_of_date=as_of_date,
    )


def _project_booking_pace(
    *,
    snapshots: Iterable[BookingSnapshotRecord],
    service_date: date,
    service_name: str,
    lookback_weeks: int,
    min_history_weeks: int,
    fallback_mode: str,
    as_of_date: date | None,
) -> BookingPaceProjection:
    target_snapshots = [
        snapshot
        for snapshot in snapshots
        if snapshot.service_date == service_date and snapshot.service_name == service_name
    ]
    latest_snapshot = _latest_snapshot(target_snapshots, as_of_date)
    if not latest_snapshot:
        return BookingPaceProjection(
            service_date=service_date,
            service_name=service_name,
            booked_so_far=0,
            expected_final=None,
            confidence=0.0,
            coverage=0.0,
            history_count=0,
            days_out=0,
            fallback_used=True,
        )

    booked_so_far = latest_snapshot.booked_covers
    days_out = (service_date - latest_snapshot.snapshot_date).days
    if days_out < 0:
        days_out = 0

    curve = compute_pace_curve(
        snapshots,
        service_name=service_name,
        as_of_date=service_date,
        lookback_weeks=lookback_weeks,
        min_history_weeks=min_history_weeks,
    )
    point = curve.points.get(days_out)

    if _has_sufficient_history(point, min_history_weeks):
        expected_final = _expected_final(booked_so_far, point.ratio)
        coverage = point.coverage
        return BookingPaceProjection(
            service_date=service_date,
            service_name=service_name,
            booked_so_far=booked_so_far,
            expected_final=expected_final,
            confidence=coverage,
            coverage=coverage,
            history_count=curve.history_count,
            days_out=days_out,
            fallback_used=False,
        )

    expected_final = _fallback_expected_final(booked_so_far, fallback_mode)
    return BookingPaceProjection(
        service_date=service_date,
        service_name=service_name,
        booked_so_far=booked_so_far,
        expected_final=expected_final,
        confidence=0.0,
        coverage=0.0,
        history_count=curve.history_count,
        days_out=days_out,
        fallback_used=True,
    )


def _resolve_cadence_config(
    tenant_id: str,
    site_id: str,
    cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if cadence_config_provider:
        return cadence_config_provider(tenant_id, site_id)
    return get_effective_cadence_config(tenant_id, site_id)


def _resolve_effective_config(
    tenant_id: str,
    site_id: str,
    effective_config_provider: Callable[[str, str], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if effective_config_provider:
        return effective_config_provider(tenant_id, site_id)
    return get_effective_config(tenant_id, site_id)


def _resolve_booking_pace_config(cadence_config: Mapping[str, Any]) -> Mapping[str, Any]:
    forecasting = cadence_config.get("forecasting") if isinstance(cadence_config, Mapping) else {}
    booking_pace = forecasting.get("booking_pace") if isinstance(forecasting, Mapping) else {}
    return booking_pace if isinstance(booking_pace, Mapping) else {}


def _resolve_timezone(effective_config: Mapping[str, Any]) -> ZoneInfo:
    tz_name = effective_config.get("timezone") if isinstance(effective_config, Mapping) else None
    if not isinstance(tz_name, str) or not tz_name:
        tz_name = "UTC"
    return ZoneInfo(tz_name)


def _build_snapshot_payload(
    *,
    tenant_id: str,
    site_id: str,
    snapshot_date: date,
    start_date: date,
    end_date: date,
    summaries: Iterable[ServiceBookingSummary],
    captured_at: datetime,
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "snapshot_date": snapshot_date.isoformat(),
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "captured_at": captured_at.replace(tzinfo=timezone.utc).isoformat(),
        "summaries": [
            {
                "service_date": summary.service_date.isoformat(),
                "service_name": summary.service_name,
                "booked_covers": summary.booked_covers,
                "booked_count": summary.booked_count,
                "source": summary.source,
                "payload": summary.payload,
            }
            for summary in summaries
        ],
    }


def _build_booking_snapshot_object_path(
    *,
    tenant_id: str,
    site_id: str,
    snapshot_date: date,
    captured_at: datetime,
    run_id: str | None,
) -> str:
    run = run_id or uuid4().hex
    timestamp = captured_at.replace(tzinfo=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return (
        f"tenants/{tenant_id}/sites/{site_id}/cadence/booking_pace/"
        f"{snapshot_date.isoformat()}/{timestamp}_{run}.json"
    )


def _store_snapshot_payload(
    *,
    gcs: GcsClient,
    bucket: str,
    object_path: str,
    payload: Mapping[str, Any],
) -> GcsObject:
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=data,
        content_type="application/json",
    )


def _final_snapshot_for_service(
    snapshots: Iterable[BookingSnapshotRecord],
    service_date: date,
) -> BookingSnapshotRecord | None:
    candidates = [snapshot for snapshot in snapshots if snapshot.snapshot_date == service_date]
    if not candidates:
        return None
    return max(candidates, key=lambda snapshot: snapshot.snapshot_date)


def _latest_snapshot(
    snapshots: Iterable[BookingSnapshotRecord],
    as_of_date: date | None,
) -> BookingSnapshotRecord | None:
    candidates = list(snapshots)
    if as_of_date is not None:
        candidates = [snapshot for snapshot in candidates if snapshot.snapshot_date <= as_of_date]
    if not candidates:
        return None
    return max(candidates, key=lambda snapshot: snapshot.snapshot_date)


def _expected_final(booked_so_far: int, ratio: float) -> int | None:
    if ratio <= 0:
        return None
    expected = math.ceil(booked_so_far / ratio)
    return max(expected, booked_so_far)


def _has_sufficient_history(point: PaceCurvePoint | None, min_history_weeks: int) -> bool:
    if point is None:
        return False
    if min_history_weeks <= 0:
        return point.sample_size > 0
    return point.sample_size >= min_history_weeks


def _fallback_expected_final(booked_so_far: int, fallback_mode: str) -> int | None:
    if fallback_mode == "use_current_bookings_only":
        return booked_so_far
    return None


def _coverage(sample_size: int, min_history_weeks: int) -> float:
    if min_history_weeks <= 0:
        return 1.0 if sample_size > 0 else 0.0
    return min(sample_size / min_history_weeks, 1.0)


def _int(value: Any, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default
