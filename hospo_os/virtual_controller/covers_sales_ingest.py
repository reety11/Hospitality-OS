from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES

DEFAULT_POS_SOURCE_SYSTEM = "pos"
DEFAULT_RESERVATIONS_SOURCE_SYSTEM = "reservations"
DEFAULT_COVERS_SOURCE_PRIORITY = ("reservations", "pos")


class CoversSalesIngestError(RuntimeError):
    pass


@dataclass(frozen=True)
class PosDailyMetrics:
    service_date: date
    net_sales_gbp: float
    covers: int | None
    source_record_id: str | None = None
    source_system: str | None = None


@dataclass(frozen=True)
class ReservationsDailyCovers:
    service_date: date
    covers: int
    source_record_id: str | None = None
    source_system: str | None = None


class PosDailyConnector:
    def list_daily_metrics(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[PosDailyMetrics]:
        raise NotImplementedError


class ReservationsDailyConnector:
    def list_daily_covers(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[ReservationsDailyCovers]:
        raise NotImplementedError


class InMemoryPosDailyConnector(PosDailyConnector):
    def __init__(self, records: Sequence[PosDailyMetrics] | None = None) -> None:
        self._records = tuple(records or ())
        self._calls: list[tuple[str, str, date | None, date | None]] = []

    def list_daily_metrics(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[PosDailyMetrics]:
        self._calls.append((tenant_id, site_id, start_date, end_date))
        return _filter_by_date(self._records, start_date=start_date, end_date=end_date)

    def list_calls(self) -> list[tuple[str, str, date | None, date | None]]:
        return list(self._calls)


class InMemoryReservationsDailyConnector(ReservationsDailyConnector):
    def __init__(self, records: Sequence[ReservationsDailyCovers] | None = None) -> None:
        self._records = tuple(records or ())
        self._calls: list[tuple[str, str, date | None, date | None]] = []

    def list_daily_covers(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[ReservationsDailyCovers]:
        self._calls.append((tenant_id, site_id, start_date, end_date))
        return _filter_by_date(self._records, start_date=start_date, end_date=end_date)

    def list_calls(self) -> list[tuple[str, str, date | None, date | None]]:
        return list(self._calls)


class CsvPosDailyConnector(PosDailyConnector):
    def __init__(self, csv_path: str | Path, source_system: str | None = None) -> None:
        self._path = Path(csv_path)
        self._source_system = _normalize_source_system(source_system, DEFAULT_POS_SOURCE_SYSTEM)
        self._calls: list[tuple[str, str, date | None, date | None]] = []

    def list_daily_metrics(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[PosDailyMetrics]:
        self._calls.append((tenant_id, site_id, start_date, end_date))
        records = load_pos_daily_records_from_csv(
            self._path, default_source_system=self._source_system
        )
        return _filter_by_date(records, start_date=start_date, end_date=end_date)

    def list_calls(self) -> list[tuple[str, str, date | None, date | None]]:
        return list(self._calls)


class CsvReservationsDailyConnector(ReservationsDailyConnector):
    def __init__(self, csv_path: str | Path, source_system: str | None = None) -> None:
        self._path = Path(csv_path)
        self._source_system = _normalize_source_system(
            source_system, DEFAULT_RESERVATIONS_SOURCE_SYSTEM
        )
        self._calls: list[tuple[str, str, date | None, date | None]] = []

    def list_daily_covers(
        self,
        *,
        tenant_id: str,
        site_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[ReservationsDailyCovers]:
        self._calls.append((tenant_id, site_id, start_date, end_date))
        records = load_reservations_daily_records_from_csv(
            self._path, default_source_system=self._source_system
        )
        return _filter_by_date(records, start_date=start_date, end_date=end_date)

    def list_calls(self) -> list[tuple[str, str, date | None, date | None]]:
        return list(self._calls)


@dataclass(frozen=True)
class SalesDailyIngestOutcome:
    status: str
    service_date: date
    source_record_id: str


@dataclass(frozen=True)
class CoversDailyIngestOutcome:
    status: str
    service_date: date
    source_record_id: str
    source: str


@dataclass(frozen=True)
class _NormalizedCoversDaily:
    service_date: date
    covers: int
    source: str
    source_system: str
    source_record_id: str


class CoversSalesIngestService:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        pos_source_system: str | None = None,
        reservations_source_system: str | None = None,
    ) -> None:
        self._bq = bq
        self._pos_source_system = _normalize_source_system(
            pos_source_system, DEFAULT_POS_SOURCE_SYSTEM
        )
        self._reservations_source_system = _normalize_source_system(
            reservations_source_system, DEFAULT_RESERVATIONS_SOURCE_SYSTEM
        )

    def ingest_sales_daily(
        self,
        *,
        tenant_id: str,
        site_id: str,
        connector: PosDailyConnector,
        start_date: date | None = None,
        end_date: date | None = None,
        now: datetime | None = None,
    ) -> tuple[SalesDailyIngestOutcome, ...]:
        cleaned_tenant = _clean_required(tenant_id, "tenant_id")
        cleaned_site = _clean_required(site_id, "site_id")
        records = connector.list_daily_metrics(
            tenant_id=cleaned_tenant,
            site_id=cleaned_site,
            start_date=start_date,
            end_date=end_date,
        )
        normalized = _normalize_pos_records(records, default_source_system=self._pos_source_system)
        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        table = VIRTUAL_CONTROLLER_TABLES["sales_daily"]

        outcomes: list[SalesDailyIngestOutcome] = []
        for record in sorted(normalized, key=lambda item: item.service_date):
            source_system = record.source_system or self._pos_source_system
            source_record_id = _resolve_source_record_id(
                record.source_record_id,
                source_system=source_system,
                service_date=record.service_date,
            )
            row = {
                "tenant_id": cleaned_tenant,
                "site_id": cleaned_site,
                "service_date": record.service_date,
                "net_sales_gbp": record.net_sales_gbp,
                "source_system": source_system,
                "source_record_id": source_record_id,
                "captured_at": timestamp,
            }
            self._bq.upsert(table, dataset, row)
            outcomes.append(
                SalesDailyIngestOutcome(
                    status="upserted",
                    service_date=record.service_date,
                    source_record_id=source_record_id,
                )
            )
        return tuple(outcomes)

    def ingest_covers_daily(
        self,
        *,
        tenant_id: str,
        site_id: str,
        reservations_connector: ReservationsDailyConnector | None = None,
        pos_connector: PosDailyConnector | None = None,
        covers_source_priority: Sequence[str] | None = None,
        site_config: Mapping[str, Any] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        now: datetime | None = None,
    ) -> tuple[CoversDailyIngestOutcome, ...]:
        cleaned_tenant = _clean_required(tenant_id, "tenant_id")
        cleaned_site = _clean_required(site_id, "site_id")

        reservations_records = (
            reservations_connector.list_daily_covers(
                tenant_id=cleaned_tenant,
                site_id=cleaned_site,
                start_date=start_date,
                end_date=end_date,
            )
            if reservations_connector is not None
            else ()
        )
        pos_records = (
            pos_connector.list_daily_metrics(
                tenant_id=cleaned_tenant,
                site_id=cleaned_site,
                start_date=start_date,
                end_date=end_date,
            )
            if pos_connector is not None
            else ()
        )
        priority = _normalize_priority(
            covers_source_priority
            if covers_source_priority is not None
            else resolve_covers_source_priority(site_config)
        )
        normalized = normalize_covers_daily(
            reservations_records=reservations_records,
            pos_records=pos_records,
            covers_source_priority=priority,
            default_pos_source_system=self._pos_source_system,
            default_reservations_source_system=self._reservations_source_system,
        )

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        table = VIRTUAL_CONTROLLER_TABLES["covers_daily"]

        outcomes: list[CoversDailyIngestOutcome] = []
        for record in sorted(normalized, key=lambda item: item.service_date):
            row = {
                "tenant_id": cleaned_tenant,
                "site_id": cleaned_site,
                "service_date": record.service_date,
                "covers": record.covers,
                "source_system": record.source_system,
                "source_record_id": record.source_record_id,
                "captured_at": timestamp,
            }
            self._bq.upsert(table, dataset, row)
            outcomes.append(
                CoversDailyIngestOutcome(
                    status="upserted",
                    service_date=record.service_date,
                    source_record_id=record.source_record_id,
                    source=record.source,
                )
            )
        return tuple(outcomes)


def resolve_covers_source_priority(config: Mapping[str, Any] | None) -> tuple[str, ...]:
    if not isinstance(config, Mapping):
        return DEFAULT_COVERS_SOURCE_PRIORITY
    raw = config.get("covers_source_priority")
    return _normalize_priority(raw)


def normalize_covers_daily(
    *,
    reservations_records: Sequence[ReservationsDailyCovers],
    pos_records: Sequence[PosDailyMetrics],
    covers_source_priority: Sequence[str] | None,
    default_pos_source_system: str,
    default_reservations_source_system: str,
) -> list[_NormalizedCoversDaily]:
    priority = _normalize_priority(covers_source_priority)
    reservations = _normalize_reservation_records(
        reservations_records,
        default_source_system=default_reservations_source_system,
    )
    pos = _normalize_pos_records(pos_records, default_source_system=default_pos_source_system)
    reservations_by_date = {record.service_date: record for record in reservations}
    pos_by_date = {record.service_date: record for record in pos if record.covers is not None}

    all_dates = sorted({*reservations_by_date.keys(), *pos_by_date.keys()})
    results: list[_NormalizedCoversDaily] = []
    for service_date in all_dates:
        selected: _NormalizedCoversDaily | None = None
        for source in priority:
            if source == "reservations":
                candidate = reservations_by_date.get(service_date)
                if candidate is not None:
                    selected = _NormalizedCoversDaily(
                        service_date=service_date,
                        covers=candidate.covers,
                        source="reservations",
                        source_system=candidate.source_system or default_reservations_source_system,
                        source_record_id=_resolve_source_record_id(
                            candidate.source_record_id,
                            source_system=(
                                candidate.source_system or default_reservations_source_system
                            ),
                            service_date=service_date,
                        ),
                    )
                    break
            elif source == "pos":
                candidate = pos_by_date.get(service_date)
                if candidate is not None and candidate.covers is not None:
                    selected = _NormalizedCoversDaily(
                        service_date=service_date,
                        covers=candidate.covers,
                        source="pos",
                        source_system=candidate.source_system or default_pos_source_system,
                        source_record_id=_resolve_source_record_id(
                            candidate.source_record_id,
                            source_system=candidate.source_system or default_pos_source_system,
                            service_date=service_date,
                        ),
                    )
                    break
        if selected is not None:
            results.append(selected)
    return results


def load_pos_daily_records_from_csv(
    path: str | Path, *, default_source_system: str | None = None
) -> list[PosDailyMetrics]:
    csv_path = Path(path)
    rows = _load_csv_rows(
        csv_path,
        required_columns=("service_date", "net_sales_gbp"),
    )
    records: list[PosDailyMetrics] = []
    for row in rows:
        records.append(
            PosDailyMetrics(
                service_date=_parse_date(row.get("service_date"), "service_date"),
                net_sales_gbp=_parse_float(row.get("net_sales_gbp"), "net_sales_gbp"),
                covers=_parse_optional_int(row.get("covers"), "covers"),
                source_record_id=_clean_optional(row.get("source_record_id")),
                source_system=_clean_optional(row.get("source_system"))
                or _normalize_source_system(default_source_system, DEFAULT_POS_SOURCE_SYSTEM),
            )
        )
    return records


def load_reservations_daily_records_from_csv(
    path: str | Path, *, default_source_system: str | None = None
) -> list[ReservationsDailyCovers]:
    csv_path = Path(path)
    rows = _load_csv_rows(
        csv_path,
        required_columns=("service_date", "covers"),
    )
    records: list[ReservationsDailyCovers] = []
    for row in rows:
        covers = _parse_optional_int(row.get("covers"), "covers")
        if covers is None:
            raise CoversSalesIngestError("Missing covers value")
        records.append(
            ReservationsDailyCovers(
                service_date=_parse_date(row.get("service_date"), "service_date"),
                covers=covers,
                source_record_id=_clean_optional(row.get("source_record_id")),
                source_system=_clean_optional(row.get("source_system"))
                or _normalize_source_system(
                    default_source_system, DEFAULT_RESERVATIONS_SOURCE_SYSTEM
                ),
            )
        )
    return records


def _normalize_pos_records(
    records: Sequence[PosDailyMetrics], *, default_source_system: str
) -> list[PosDailyMetrics]:
    aggregated: dict[date, PosDailyMetrics] = {}
    for record in records:
        service_date = record.service_date
        covers = record.covers
        if covers is not None and covers < 0:
            raise CoversSalesIngestError("covers must be non-negative")
        existing = aggregated.get(service_date)
        source_system = record.source_system or default_source_system
        if existing is None:
            aggregated[service_date] = PosDailyMetrics(
                service_date=service_date,
                net_sales_gbp=record.net_sales_gbp,
                covers=covers,
                source_record_id=record.source_record_id,
                source_system=source_system,
            )
            continue
        summed_covers = _sum_optional_int(existing.covers, covers)
        aggregated[service_date] = PosDailyMetrics(
            service_date=service_date,
            net_sales_gbp=existing.net_sales_gbp + record.net_sales_gbp,
            covers=summed_covers,
            source_record_id=existing.source_record_id or record.source_record_id,
            source_system=existing.source_system or source_system,
        )
    return list(aggregated.values())


def _normalize_reservation_records(
    records: Sequence[ReservationsDailyCovers], *, default_source_system: str
) -> list[ReservationsDailyCovers]:
    aggregated: dict[date, ReservationsDailyCovers] = {}
    for record in records:
        service_date = record.service_date
        if record.covers < 0:
            raise CoversSalesIngestError("covers must be non-negative")
        existing = aggregated.get(service_date)
        source_system = record.source_system or default_source_system
        if existing is None:
            aggregated[service_date] = ReservationsDailyCovers(
                service_date=service_date,
                covers=record.covers,
                source_record_id=record.source_record_id,
                source_system=source_system,
            )
            continue
        aggregated[service_date] = ReservationsDailyCovers(
            service_date=service_date,
            covers=existing.covers + record.covers,
            source_record_id=existing.source_record_id or record.source_record_id,
            source_system=existing.source_system or source_system,
        )
    return list(aggregated.values())


def _filter_by_date(
    records: Sequence[PosDailyMetrics] | Sequence[ReservationsDailyCovers],
    *,
    start_date: date | None,
    end_date: date | None,
) -> list:
    filtered: list = []
    for record in records:
        if start_date and record.service_date < start_date:
            continue
        if end_date and record.service_date > end_date:
            continue
        filtered.append(record)
    return filtered


def _normalize_priority(priority: Sequence[str] | None) -> tuple[str, ...]:
    if not priority:
        return DEFAULT_COVERS_SOURCE_PRIORITY
    cleaned: list[str] = []
    for item in priority:
        if not isinstance(item, str):
            continue
        value = item.strip().lower()
        if value in DEFAULT_COVERS_SOURCE_PRIORITY and value not in cleaned:
            cleaned.append(value)
    return tuple(cleaned) if cleaned else DEFAULT_COVERS_SOURCE_PRIORITY


def _normalize_source_system(value: str | None, default: str) -> str:
    cleaned = (value or "").strip()
    if cleaned:
        return cleaned
    return default


def _resolve_source_record_id(
    source_record_id: str | None,
    *,
    source_system: str,
    service_date: date,
) -> str:
    cleaned = _clean_optional(source_record_id)
    if cleaned:
        return cleaned
    source_tag = (source_system or "source").strip() or "source"
    return f"{source_tag}:{service_date.isoformat()}"


def _load_csv_rows(path: Path, *, required_columns: Iterable[str]) -> list[dict[str, str]]:
    if not path.exists():
        raise CoversSalesIngestError(f"CSV fixture not found: {path}")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        missing = [column for column in required_columns if column not in fieldnames]
        if missing:
            raise CoversSalesIngestError(
                f"CSV fixture missing columns: {', '.join(sorted(missing))}"
            )
        return [{key: value for key, value in row.items()} for row in reader if row is not None]


def _parse_date(value: Any, field_name: str) -> date:
    text = str(value or "").strip()
    if not text:
        raise CoversSalesIngestError(f"Missing {field_name}")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise CoversSalesIngestError(f"Invalid {field_name}: {text}") from exc


def _parse_float(value: Any, field_name: str) -> float:
    text = str(value or "").strip()
    if not text:
        raise CoversSalesIngestError(f"Missing {field_name}")
    try:
        return float(text)
    except ValueError as exc:
        raise CoversSalesIngestError(f"Invalid {field_name}: {text}") from exc


def _parse_optional_int(value: Any, field_name: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError as exc:
        raise CoversSalesIngestError(f"Invalid {field_name}: {text}") from exc


def _sum_optional_int(left: int | None, right: int | None) -> int | None:
    if left is None and right is None:
        return None
    return int((left or 0) + (right or 0))


def _clean_required(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise CoversSalesIngestError(f"Missing {field_name}")
    return cleaned


def _clean_optional(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    return cleaned


__all__ = [
    "CoversSalesIngestError",
    "PosDailyMetrics",
    "ReservationsDailyCovers",
    "PosDailyConnector",
    "ReservationsDailyConnector",
    "InMemoryPosDailyConnector",
    "InMemoryReservationsDailyConnector",
    "CsvPosDailyConnector",
    "CsvReservationsDailyConnector",
    "SalesDailyIngestOutcome",
    "CoversDailyIngestOutcome",
    "CoversSalesIngestService",
    "resolve_covers_source_priority",
    "normalize_covers_daily",
    "load_pos_daily_records_from_csv",
    "load_reservations_daily_records_from_csv",
]
