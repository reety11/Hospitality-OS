from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from typing import Mapping, Sequence

from hospo_os.storage.bq_client import (
    BqClient,
    BqQueryJob,
    BqQueryParameter,
    BqQueryRecord,
)


@dataclass(frozen=True)
class GoogleBigQueryJob:
    job_id: str


class GoogleBigQueryClient(BqClient):
    def __init__(self, *, project: str | None = None) -> None:
        try:
            from google.cloud import bigquery  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover - import guard
            raise RuntimeError("google-cloud-bigquery is required for GoogleBigQueryClient") from exc
        self._bq = bigquery
        self._client = bigquery.Client(project=project)
        self._location = (
            os.environ.get("HOSPO_BQ_LOCATION")
            or os.environ.get("BQ_LOCATION")
            or os.environ.get("BIGQUERY_LOCATION")
        )

    def query(self, sql: str, parameters: Sequence[BqQueryParameter] | None = None) -> BqQueryJob:
        record = BqQueryRecord(sql=sql, parameters=tuple(parameters or ()))
        job_config = self._build_job_config(record.parameters)
        job = self._client.query(sql, job_config=job_config, location=self._location)
        return BqQueryJob(query=record, job_id=job.job_id)

    def query_rows(
        self, sql: str, parameters: Sequence[BqQueryParameter] | None = None
    ) -> Sequence[Mapping[str, object]]:
        record = BqQueryRecord(sql=sql, parameters=tuple(parameters or ()))
        job_config = self._build_job_config(record.parameters)
        job = self._client.query(sql, job_config=job_config, location=self._location)
        rows = job.result()
        return [dict(row) for row in rows]

    def _build_job_config(self, parameters: Sequence[BqQueryParameter]):
        if not parameters:
            return None
        query_parameters = []
        for param in parameters:
            type_hint = param.type_hint or _infer_type_hint(param.value)
            query_parameters.append(
                self._bq.ScalarQueryParameter(param.name, type_hint, param.value)
            )
        return self._bq.QueryJobConfig(query_parameters=query_parameters)


def _infer_type_hint(value: object) -> str:
    if isinstance(value, bool):
        return "BOOL"
    if isinstance(value, int):
        return "INT64"
    if isinstance(value, float):
        return "FLOAT64"
    if isinstance(value, (dict, list, tuple)):
        return "JSON"
    if isinstance(value, datetime):
        return "TIMESTAMP"
    if isinstance(value, date):
        return "DATE"
    return "STRING"


__all__ = ["GoogleBigQueryClient"]
