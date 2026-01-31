from __future__ import annotations

import json
from pathlib import Path

from hospo_os.org_memory.bq import ORG_MEMORY_TABLES
from hospo_os.storage.bq import create_table_ddl, dataset_name, merge_statement


def _load_prd() -> dict:
    prd_path = Path(__file__).resolve().parents[2] / "prds" / "prd_org_memory_v0.1.1.json"
    return json.loads(prd_path.read_text())


def _canonical_tables(prd: dict) -> dict[str, dict]:
    return {table["name"]: table for table in prd["data_contracts"]["canonical_tables"]}


def _expected_partition_clause(partitioning: str) -> str:
    return partitioning.replace("partition by", "PARTITION BY")


def test_org_memory_tables_registry_matches_prd() -> None:
    prd = _load_prd()
    canonical = _canonical_tables(prd)

    assert set(ORG_MEMORY_TABLES.keys()) == set(canonical.keys())

    for table_name, table in ORG_MEMORY_TABLES.items():
        expected_keys = canonical[table_name]["key_fields"]
        assert list(table.primary_key) == expected_keys


def test_org_memory_tables_partitioning_and_ddls() -> None:
    prd = _load_prd()
    canonical = _canonical_tables(prd)
    dataset = dataset_name("demo")
    assert dataset == "hospo_demo"

    for table_name, table in ORG_MEMORY_TABLES.items():
        ddl = create_table_ddl(table, dataset)
        assert "CREATE TABLE IF NOT EXISTS" in ddl
        assert f"`{dataset}.{table_name}`" in ddl
        assert "CLUSTER BY" not in ddl

        partitioning = canonical[table_name]["partitioning"]
        if partitioning == "none":
            assert "PARTITION BY" not in ddl
        else:
            assert _expected_partition_clause(partitioning) in ddl


def test_org_memory_tables_merge_uses_primary_keys() -> None:
    dataset = dataset_name("tenant")
    for table_name, table in ORG_MEMORY_TABLES.items():
        stmt = merge_statement(table, dataset)
        assert "WHEN MATCHED" in stmt
        assert "WHEN NOT MATCHED" in stmt
        for key in table.primary_key:
            assert f"target.{key} = source.{key}" in stmt, table_name
