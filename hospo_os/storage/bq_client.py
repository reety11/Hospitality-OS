from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Mapping, Sequence

from hospo_os.storage.bq import BqTable, dataset_name, merge_statement, qualify_table


@dataclass(frozen=True)
class BqQueryParameter:
    name: str
    value: object
    type_hint: str | None = None


@dataclass(frozen=True)
class BqQueryRecord:
    sql: str
    parameters: tuple[BqQueryParameter, ...]


@dataclass(frozen=True)
class BqQueryJob:
    query: BqQueryRecord
    job_id: str


class BqClient:
    def query(self, sql: str, parameters: Sequence[BqQueryParameter] | None = None) -> BqQueryJob:
        raise NotImplementedError

    def query_rows(
        self, sql: str, parameters: Sequence[BqQueryParameter] | None = None
    ) -> Sequence[Mapping[str, object]]:
        raise NotImplementedError


class InMemoryBqClient(BqClient):
    def __init__(self) -> None:
        self._queries: list[BqQueryRecord] = []
        self._counter = 0
        self._result_queue: list[list[Mapping[str, object]]] = []

    @property
    def queries(self) -> Sequence[BqQueryRecord]:
        return tuple(self._queries)

    def query(self, sql: str, parameters: Sequence[BqQueryParameter] | None = None) -> BqQueryJob:
        record = BqQueryRecord(sql=sql, parameters=tuple(parameters or ()))
        self._queries.append(record)
        self._counter += 1
        return BqQueryJob(query=record, job_id=f"mem_{self._counter}")

    def query_rows(
        self, sql: str, parameters: Sequence[BqQueryParameter] | None = None
    ) -> Sequence[Mapping[str, object]]:
        self.query(sql, parameters)
        if self._result_queue:
            return self._result_queue.pop(0)
        return ()

    def push_query_results(self, rows: Sequence[Mapping[str, object]]) -> None:
        self._result_queue.append([dict(row) for row in rows])


class BigQueryAdapter:
    def __init__(self, client: BqClient, project: str | None = None) -> None:
        self._client = client
        self._project = project

    @property
    def project(self) -> str | None:
        return self._project

    def dataset_for_tenant(self, tenant_slug: str) -> str:
        return dataset_name(tenant_slug)

    def table_ref(self, dataset: str, table: str) -> str:
        if self._project:
            return f"{self._project}.{dataset}.{table}"
        return f"{dataset}.{table}"

    def qualified_table(self, dataset: str, table: str) -> str:
        return qualify_table(self._dataset_name(dataset), table)

    def query(
        self,
        sql: str,
        parameters: Mapping[str, object] | Sequence[BqQueryParameter] | None = None,
    ) -> BqQueryJob:
        normalized = self._normalize_parameters(parameters)
        return self._client.query(sql, normalized)

    def query_rows(
        self,
        sql: str,
        parameters: Mapping[str, object] | Sequence[BqQueryParameter] | None = None,
    ) -> list[Mapping[str, object]]:
        normalized = self._normalize_parameters(parameters)
        query_rows = getattr(self._client, "query_rows", None)
        if callable(query_rows):
            return list(query_rows(sql, normalized))
        job = self._client.query(sql, normalized)
        result = getattr(job, "result", None)
        if callable(result):
            return [dict(row) for row in result()]
        return []

    def upsert(self, table: BqTable, dataset: str, row: Mapping[str, object]) -> BqQueryJob:
        cleaned = _to_bq_values(row)
        self._ensure_primary_keys(table, cleaned)
        params = [
            BqQueryParameter(
                name=field.name,
                value=_coerce_for_field(field.type, cleaned.get(field.name)),
                type_hint=field.type,
            )
            for field in table.fields
        ]
        sql = merge_statement(table, dataset)
        return self._client.query(sql, params)

    def upsert_for_tenant(
        self, table: BqTable, tenant_slug: str, row: Mapping[str, object]
    ) -> BqQueryJob:
        dataset = self.dataset_for_tenant(tenant_slug)
        return self.upsert(table, dataset, row)

    def _normalize_parameters(
        self, parameters: Mapping[str, object] | Sequence[BqQueryParameter] | None
    ) -> Sequence[BqQueryParameter]:
        if parameters is None:
            return ()
        if isinstance(parameters, Mapping):
            return tuple(
                BqQueryParameter(name=key, value=value) for key, value in parameters.items()
            )
        return tuple(parameters)

    def _ensure_primary_keys(self, table: BqTable, row: Mapping[str, object]) -> None:
        missing = [key for key in table.primary_key if key not in row]
        if missing:
            raise ValueError(f"Missing primary keys for {table.name}: {', '.join(sorted(missing))}")

    def _dataset_name(self, dataset: str) -> str:
        if self._project:
            return f"{self._project}.{dataset}"
        return dataset


def _to_bq_values(value: object) -> object:
    if value is None:
        return None
    if is_dataclass(value):
        return {field.name: _to_bq_values(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, (datetime, date, time)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple):
        return [_to_bq_values(item) for item in value]
    if isinstance(value, list):
        return [_to_bq_values(item) for item in value]
    if isinstance(value, Mapping):
        return {key: _to_bq_values(val) for key, val in value.items()}
    return value


def _coerce_for_field(field_type: str, value: object) -> object:
    if value is None:
        return None
    if field_type == "TIMESTAMP":
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                return value
    if field_type == "DATE":
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                return value
    if field_type == "NUMERIC" and isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    return value


__all__ = [
    "BqClient",
    "BqQueryJob",
    "BqQueryParameter",
    "BqQueryRecord",
    "BigQueryAdapter",
    "InMemoryBqClient",
]
