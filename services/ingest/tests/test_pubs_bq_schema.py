from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from ingest.pubs import bq_schema


class _FakeQueryJob:
    def result(self) -> None:
        return None


@dataclass(frozen=True)
class _QueryCall:
    query: str
    location: str


class _FakeClient:
    def __init__(self, existing_tables: set[str] | None = None) -> None:
        self._existing_tables = existing_tables or set()
        self.get_table_calls: list[str] = []
        self.query_calls: list[_QueryCall] = []

    def get_table(self, table_ref: str) -> object:
        self.get_table_calls.append(table_ref)
        if table_ref not in self._existing_tables:
            raise KeyError("missing table")
        return {"table": table_ref}

    def query(self, query: str, *, location: str) -> _FakeQueryJob:
        self.query_calls.append(_QueryCall(query=query, location=location))
        return _FakeQueryJob()


def test_pubs_sql_files_exist_for_each_table() -> None:
    for table_id in bq_schema.PUBS_TABLE_IDS:
        ddl_path = bq_schema.SQL_DIR / f"{table_id}.sql"
        assert ddl_path.exists()


def test_ensure_pubs_tables_reads_ddl_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    table_ids = ("table_one", "table_two")
    for table_id in table_ids:
        ddl_path = tmp_path / f"{table_id}.sql"
        ddl_path.write_text(
            "CREATE TABLE IF NOT EXISTS `{{dataset_id}}."
            f"{table_id}` (id STRING); -- {table_id}",
            encoding="utf-8",
        )

    monkeypatch.setattr(bq_schema, "PUBS_TABLE_IDS", table_ids)
    monkeypatch.setattr(bq_schema, "SQL_DIR", tmp_path)

    client = _FakeClient()
    bq_schema.ensure_pubs_tables(client, dataset_id="proj.dataset", bq_location="EU")

    assert len(client.query_calls) == 2
    assert "-- table_one" in client.query_calls[0].query
    assert "`proj.dataset.table_one`" in client.query_calls[0].query
    assert "-- table_two" in client.query_calls[1].query
    assert "`proj.dataset.table_two`" in client.query_calls[1].query


def test_ensure_pubs_tables_creates_only_missing_tables() -> None:
    dataset_id = "proj.dataset"
    existing_table_ref = f"{dataset_id}.pubs_raw_osm"
    client = _FakeClient(existing_tables={existing_table_ref})

    bq_schema.ensure_pubs_tables(client, dataset_id=dataset_id, bq_location="EU")

    assert len(client.get_table_calls) == len(bq_schema.PUBS_TABLE_IDS)
    assert len(client.query_calls) == len(bq_schema.PUBS_TABLE_IDS) - 1
    assert all(existing_table_ref not in call.query for call in client.query_calls)


def test_ensure_pubs_tables_passes_bq_location() -> None:
    client = _FakeClient()

    bq_schema.ensure_pubs_tables(
        client,
        dataset_id="proj.dataset",
        bq_location="europe-west2",
    )

    assert client.query_calls
    assert {call.location for call in client.query_calls} == {"europe-west2"}
