from __future__ import annotations

import pytest

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.bq import BqField, BqTable, merge_statement


def _sample_table() -> BqTable:
    return BqTable(
        name="tasks",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("task_id", "STRING"),
            BqField("status", "STRING"),
        ),
        primary_key=("tenant_id", "task_id"),
    )


def test_bigquery_adapter_helpers() -> None:
    client = InMemoryBqClient()
    adapter = BigQueryAdapter(client, project="demo-project")

    dataset = adapter.dataset_for_tenant("demo")
    assert dataset == "hospo_demo"

    table_ref = adapter.table_ref(dataset, "invoice_headers")
    assert table_ref == "demo-project.hospo_demo.invoice_headers"

    qualified = adapter.qualified_table(dataset, "invoice_headers")
    assert qualified == "`demo-project.hospo_demo.invoice_headers`"


def test_bigquery_adapter_query_parameters() -> None:
    client = InMemoryBqClient()
    adapter = BigQueryAdapter(client)

    adapter.query("SELECT @foo AS value", {"foo": 123})

    assert len(client.queries) == 1
    record = client.queries[0]
    assert record.sql == "SELECT @foo AS value"
    assert record.parameters[0].name == "foo"
    assert record.parameters[0].value == 123


def test_bigquery_adapter_upsert_uses_merge_statement() -> None:
    client = InMemoryBqClient()
    adapter = BigQueryAdapter(client)
    table = _sample_table()

    row = {"tenant_id": "t1", "task_id": "task-1", "status": "open"}
    adapter.upsert(table, "hospo_demo", row)

    assert len(client.queries) == 1
    record = client.queries[0]
    assert record.sql == merge_statement(table, "hospo_demo")
    assert [param.name for param in record.parameters] == [field.name for field in table.fields]
    assert [param.value for param in record.parameters] == [
        row[field.name] for field in table.fields
    ]


def test_bigquery_adapter_upsert_requires_primary_keys() -> None:
    client = InMemoryBqClient()
    adapter = BigQueryAdapter(client)
    table = _sample_table()

    with pytest.raises(ValueError, match="Missing primary keys"):
        adapter.upsert(table, "hospo_demo", {"task_id": "task-1"})
