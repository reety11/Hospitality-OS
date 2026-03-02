from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Protocol


class _DatasetsClient(Protocol):
    def get(self, dataset_ref: Any) -> Any: ...
    def create(self, dataset: Any) -> Any: ...


class _TablesClient(Protocol):
    def get(self, table_ref: Any) -> Any: ...
    def create(self, table: Any, *, exists_ok: bool = False) -> Any: ...


class _BigQueryClient(Protocol):
    @property
    def project(self) -> str: ...

    @property
    def datasets(self) -> _DatasetsClient: ...

    @property
    def tables(self) -> _TablesClient: ...


@dataclass(frozen=True)
class BigQueryEnv:
    project_id: str
    dataset_id: str


def read_bq_env(*, environ: dict[str, str] | None = None) -> BigQueryEnv:
    env = os.environ if environ is None else environ
    project_id = env.get("BQ_PROJECT")
    dataset_id = env.get("BQ_DATASET")
    if not project_id:
        raise ValueError("BQ_PROJECT env var is required")
    if not dataset_id:
        raise ValueError("BQ_DATASET env var is required")
    return BigQueryEnv(project_id=project_id, dataset_id=dataset_id)


class BigQueryHelper:
    def __init__(self, client: _BigQueryClient, env: BigQueryEnv) -> None:
        self._client = client
        self._env = env

    @property
    def project_id(self) -> str:
        return self._env.project_id

    @property
    def dataset_id(self) -> str:
        return self._env.dataset_id

    def dataset_ref(self) -> Any:
        return f"{self.project_id}.{self.dataset_id}"

    def table_ref(self, table_id: str) -> Any:
        return f"{self.project_id}.{self.dataset_id}.{table_id}"

    def ensure_dataset(self) -> None:
        try:
            self._client.datasets.get(self.dataset_ref())
            return
        except Exception:
            self._client.datasets.create(self.dataset_ref())

    def ensure_table(self, table_id: str, *, schema: Any | None = None) -> None:
        table_ref = self.table_ref(table_id)
        try:
            self._client.tables.get(table_ref)
            return
        except Exception:
            self._client.tables.create({"table": table_ref, "schema": schema}, exists_ok=True)


def raw_table_schemas() -> dict[str, dict[str, Any]]:
    """Return raw table schema metadata.

    This is intentionally minimal and exists to ensure stable raw inputs for dbt.
    We standardize on:
    - Partition by `ingestion_date`
    - Cluster by `site_id`
    """

    def _schema(
        *,
        table: str,
        description: str,
        columns: list[dict[str, str]],
    ) -> dict[str, Any]:
        return {
            "table_id": table,
            "description": description,
            "partition": {"field": "ingestion_date", "type": "DAY"},
            "cluster": ["site_id"],
            "columns": columns,
        }

    standard_metadata_columns = [
        {"name": "ingestion_date", "type": "DATE"},
        {"name": "ingested_at", "type": "TIMESTAMP"},
        {"name": "site_id", "type": "STRING"},
        {"name": "provider", "type": "STRING"},
    ]

    payload_columns = [
        *standard_metadata_columns,
        {"name": "payload", "type": "JSON"},
    ]

    return {
        "toast_checks": _schema(
            table="toast_checks",
            description="Raw Toast check/receipt payloads (one row per payload).",
            columns=payload_columns,
        ),
        "toast_line_items": _schema(
            table="toast_line_items",
            description="Raw Toast line item payloads (one row per payload).",
            columns=payload_columns,
        ),
        "opentable_reservations": _schema(
            table="opentable_reservations",
            description="Raw OpenTable reservation payloads (one row per payload).",
            columns=payload_columns,
        ),
        "xero_invoices": _schema(
            table="xero_invoices",
            description="Raw Xero invoice payloads (one row per payload).",
            columns=payload_columns,
        ),
    }


def ensure_raw_tables(helper: BigQueryHelper) -> None:
    """Ensure the canonical raw dataset + tables exist.

    Today this is code-created and intentionally idempotent.
    """

    helper.ensure_dataset()
    for table_id, schema in raw_table_schemas().items():
        helper.ensure_table(table_id, schema=schema)
