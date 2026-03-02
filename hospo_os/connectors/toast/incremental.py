from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone, timedelta
from typing import Mapping

from hospo_os.connectors.cursors import BigQueryConnectorCursorStore, ConnectorCursor
from hospo_os.connectors.toast.backfill import (
    DEFAULT_INCREMENTAL_OVERLAP_DAYS,
    ToastBackfillRunResult,
    ToastBackfillService,
    ToastBackfillWindow,
    ToastSiteConfig,
)

DEFAULT_CURSOR_ENTITY = "orders_bulk"
DEFAULT_CURSOR_TYPE = "service_date"


@dataclass(frozen=True)
class ToastIncrementalRunResult:
    tenant_id: str
    run_id: str
    window: ToastBackfillWindow
    counts: Mapping[str, int]
    status: str
    started_at: datetime
    finished_at: datetime
    cursor_updates: Mapping[str, str]


class ToastIncrementalSyncService:
    def __init__(
        self,
        *,
        backfill: ToastBackfillService,
        cursor_store: BigQueryConnectorCursorStore,
        overlap_days: int | None = None,
    ) -> None:
        self._backfill = backfill
        self._cursor_store = cursor_store
        self._overlap_days = overlap_days if overlap_days is not None else DEFAULT_INCREMENTAL_OVERLAP_DAYS

    def run_incremental(
        self,
        *,
        tenant_id: str,
        site_id: str,
        site_config: ToastSiteConfig,
        now_utc: datetime | None = None,
    ) -> ToastIncrementalRunResult:
        now = now_utc or datetime.now(timezone.utc)
        cursor = self._cursor_store.get(
            tenant_id=tenant_id,
            connector_name="toast",
            site_id=site_id,
            entity_name=DEFAULT_CURSOR_ENTITY,
        )
        if cursor:
            start_date = _parse_cursor_date(cursor.cursor_value) - timedelta(days=self._overlap_days)
        else:
            start_date = now.date() - timedelta(days=self._overlap_days)
        end_date = now.date()
        window = ToastBackfillWindow(start_date=start_date, end_date=end_date)
        result = self._backfill.run_backfill(
            tenant_id=tenant_id,
            site_config=site_config,
            window=window,
            now_utc=now,
        )
        new_cursor = ConnectorCursor(
            tenant_id=tenant_id,
            connector_name="toast",
            site_id=site_id,
            entity_name=DEFAULT_CURSOR_ENTITY,
            cursor_type=DEFAULT_CURSOR_TYPE,
            cursor_value=end_date.isoformat(),
            updated_at=now,
        )
        self._cursor_store.upsert(new_cursor)
        return ToastIncrementalRunResult(
            tenant_id=result.tenant_id,
            run_id=result.run_id,
            window=result.window,
            counts=result.counts,
            status=result.status,
            started_at=result.started_at,
            finished_at=result.finished_at,
            cursor_updates={DEFAULT_CURSOR_ENTITY: end_date.isoformat()},
        )


def _parse_cursor_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return datetime.now(timezone.utc).date()


__all__ = [
    "ToastIncrementalRunResult",
    "ToastIncrementalSyncService",
]
