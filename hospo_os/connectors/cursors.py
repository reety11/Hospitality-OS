from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from hospo_os.connectors.bq import CONNECTOR_CURSORS_TABLE
from hospo_os.storage import BigQueryAdapter


@dataclass(frozen=True)
class ConnectorCursor:
    tenant_id: str
    connector_name: str
    site_id: str | None
    entity_name: str
    cursor_type: str
    cursor_value: str
    updated_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "connector_name": self.connector_name,
            "site_id": self.site_id,
            "entity_name": self.entity_name,
            "cursor_type": self.cursor_type,
            "cursor_value": self.cursor_value,
            "updated_at": self.updated_at,
        }


class ConnectorCursorStore:
    def upsert(self, cursor: ConnectorCursor) -> ConnectorCursor:
        raise NotImplementedError

    def get(
        self, *, tenant_id: str, connector_name: str, site_id: str | None, entity_name: str
    ) -> ConnectorCursor | None:
        raise NotImplementedError


class InMemoryConnectorCursorStore(ConnectorCursorStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str | None, str], ConnectorCursor] = {}

    def upsert(self, cursor: ConnectorCursor) -> ConnectorCursor:
        key = (cursor.tenant_id, cursor.connector_name, cursor.site_id, cursor.entity_name)
        self._records[key] = cursor
        return cursor

    def get(
        self, *, tenant_id: str, connector_name: str, site_id: str | None, entity_name: str
    ) -> ConnectorCursor | None:
        return self._records.get((tenant_id, connector_name, site_id, entity_name))


class BigQueryConnectorCursorStore(ConnectorCursorStore):
    def __init__(self, *, bq: BigQueryAdapter) -> None:
        self._bq = bq

    def upsert(self, cursor: ConnectorCursor) -> ConnectorCursor:
        dataset = self._bq.dataset_for_tenant(cursor.tenant_id)
        self._bq.upsert(CONNECTOR_CURSORS_TABLE, dataset, cursor.as_dict())
        return cursor

    def get(
        self, *, tenant_id: str, connector_name: str, site_id: str | None, entity_name: str
    ) -> ConnectorCursor | None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        qualified = self._bq.qualified_table(dataset, CONNECTOR_CURSORS_TABLE.name)
        params: dict[str, object] = {
            "tenant_id": tenant_id,
            "connector_name": connector_name,
            "entity_name": entity_name,
        }
        if site_id is None:
            site_clause = "site_id IS NULL"
        else:
            site_clause = "site_id = @site_id"
            params["site_id"] = site_id
        sql = (
            "SELECT tenant_id, connector_name, site_id, entity_name, cursor_type, "
            "cursor_value, updated_at "
            f"FROM {qualified} "
            "WHERE tenant_id = @tenant_id "
            "AND connector_name = @connector_name "
            "AND entity_name = @entity_name "
            f"AND {site_clause} "
            "LIMIT 1"
        )
        rows = self._bq.query_rows(sql, params)
        if not rows:
            return None
        row = rows[0]
        return ConnectorCursor(
            tenant_id=str(row.get("tenant_id") or ""),
            connector_name=str(row.get("connector_name") or ""),
            site_id=row.get("site_id"),
            entity_name=str(row.get("entity_name") or ""),
            cursor_type=str(row.get("cursor_type") or ""),
            cursor_value=str(row.get("cursor_value") or ""),
            updated_at=_coerce_datetime(row.get("updated_at")),
        )


def _coerce_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return datetime.now(timezone.utc)
    return datetime.now(timezone.utc)


__all__ = [
    "BigQueryConnectorCursorStore",
    "ConnectorCursor",
    "ConnectorCursorStore",
    "InMemoryConnectorCursorStore",
]
