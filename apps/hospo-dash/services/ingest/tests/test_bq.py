from __future__ import annotations

import pytest

from ingest.bq import BigQueryEnv, BigQueryHelper, read_bq_env


class _FakeDatasets:
    def __init__(self) -> None:
        self.created: list[object] = []
        self._existing: set[object] = set()

    def seed_existing(self, ref: object) -> None:
        self._existing.add(ref)

    def get(self, dataset_ref: object) -> object:
        if dataset_ref not in self._existing:
            raise KeyError("missing dataset")
        return {"dataset": dataset_ref}

    def create(self, dataset: object) -> object:
        self.created.append(dataset)
        self._existing.add(dataset)
        return {"dataset": dataset}


class _FakeTables:
    def __init__(self) -> None:
        self.created: list[tuple[object, bool]] = []
        self._existing: set[object] = set()

    def seed_existing(self, ref: object) -> None:
        self._existing.add(ref)

    def get(self, table_ref: object) -> object:
        if table_ref not in self._existing:
            raise KeyError("missing table")
        return {"table": table_ref}

    def create(self, table: object, *, exists_ok: bool = False) -> object:
        self.created.append((table, exists_ok))
        if isinstance(table, dict) and "table" in table:
            self._existing.add(table["table"])
        return {"table": table}


class _FakeClient:
    def __init__(self, project: str) -> None:
        self._project = project
        self.datasets = _FakeDatasets()
        self.tables = _FakeTables()

    @property
    def project(self) -> str:
        return self._project


def test_read_bq_env_requires_vars() -> None:
    with pytest.raises(ValueError, match="BQ_PROJECT"):
        read_bq_env(environ={})

    with pytest.raises(ValueError, match="BQ_DATASET"):
        read_bq_env(environ={"BQ_PROJECT": "p"})


def test_ensure_dataset_creates_if_missing() -> None:
    client = _FakeClient(project="proj")
    helper = BigQueryHelper(client, BigQueryEnv(project_id="proj", dataset_id="raw"))
    helper.ensure_dataset()
    assert client.datasets.created == ["proj.raw"]


def test_ensure_dataset_noop_if_exists() -> None:
    client = _FakeClient(project="proj")
    client.datasets.seed_existing("proj.raw")
    helper = BigQueryHelper(client, BigQueryEnv(project_id="proj", dataset_id="raw"))
    helper.ensure_dataset()
    assert client.datasets.created == []


def test_ensure_table_creates_if_missing() -> None:
    client = _FakeClient(project="proj")
    helper = BigQueryHelper(client, BigQueryEnv(project_id="proj", dataset_id="raw"))
    helper.ensure_table("events", schema=[{"name": "id", "type": "STRING"}])
    assert client.tables.created == [
        (
            {"table": "proj.raw.events", "schema": [{"name": "id", "type": "STRING"}]},
            True,
        )
    ]


def test_ensure_table_noop_if_exists() -> None:
    client = _FakeClient(project="proj")
    client.tables.seed_existing("proj.raw.events")
    helper = BigQueryHelper(client, BigQueryEnv(project_id="proj", dataset_id="raw"))
    helper.ensure_table("events")
    assert client.tables.created == []

