from __future__ import annotations


from typing import Any

from ingest.bq import BigQueryEnv, BigQueryHelper, ensure_raw_tables


class _FakeDatasets:
    def __init__(self) -> None:
        self.created: list[object] = []

    def get(self, dataset_ref: object) -> object:
        raise Exception("not found")

    def create(self, dataset: object) -> object:
        self.created.append(dataset)
        return dataset


class _FakeTables:
    def __init__(self) -> None:
        self.created: list[tuple[dict[str, Any], bool]] = []

    def get(self, table_ref: object) -> object:
        raise Exception("not found")

    def create(self, table: dict[str, Any], *, exists_ok: bool = False) -> dict[str, Any]:
        self.created.append((table, exists_ok))
        return table


class _FakeClient:
    project = "proj"

    def __init__(self) -> None:
        self.datasets = _FakeDatasets()
        self.tables = _FakeTables()


def test_ensure_raw_tables_creates_expected_ids() -> None:
    client = _FakeClient()
    helper = BigQueryHelper(client, BigQueryEnv(project_id="proj", dataset_id="raw"))

    ensure_raw_tables(helper)

    created_table_refs = [t[0]["table"] for t in client.tables.created]
    assert created_table_refs == [
        "proj.raw.toast_checks",
        "proj.raw.toast_line_items",
        "proj.raw.opentable_reservations",
        "proj.raw.xero_invoices",
    ]

    for table, exists_ok in client.tables.created:
        assert exists_ok is True
        schema = table["schema"]
        assert schema["partition"]["field"] == "ingestion_date"
        assert schema["cluster"] == ["site_id"]
