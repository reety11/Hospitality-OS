from __future__ import annotations

import json
from pathlib import Path

from hospo_os.storage.bq import create_table_ddl, dataset_name, merge_statement
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES


def _load_prd() -> dict:
    prd_path = Path(__file__).resolve().parents[2] / "prds" / "prd_virtual_controller_v0.1.json"
    return json.loads(prd_path.read_text())


def test_virtual_controller_bq_table_coverage() -> None:
    prd = _load_prd()
    canonical = prd["data_contracts"]["canonical_tables"]
    assert set(VIRTUAL_CONTROLLER_TABLES.keys()) == set(canonical.keys())


def test_virtual_controller_bq_required_fields() -> None:
    prd = _load_prd()
    canonical = prd["data_contracts"]["canonical_tables"]

    for table_name, table in VIRTUAL_CONTROLLER_TABLES.items():
        required_fields = set(canonical[table_name]["required_fields"])
        present_fields = set(table.field_names)
        missing = required_fields - present_fields
        assert not missing, f"Missing fields for {table_name}: {sorted(missing)}"


def test_virtual_controller_bq_dataset_convention_and_ddls() -> None:
    dataset = dataset_name("demo")
    assert dataset == "hospo_demo"

    for table_name, table in VIRTUAL_CONTROLLER_TABLES.items():
        ddl = create_table_ddl(table, dataset)
        assert "CREATE TABLE IF NOT EXISTS" in ddl
        assert f"`{dataset}.{table_name}`" in ddl


def test_virtual_controller_bq_merge_uses_primary_keys() -> None:
    dataset = dataset_name("tenant")
    for table_name, table in VIRTUAL_CONTROLLER_TABLES.items():
        stmt = merge_statement(table, dataset)
        assert "WHEN MATCHED" in stmt
        assert "WHEN NOT MATCHED" in stmt
        for key in table.primary_key:
            assert f"target.{key} = source.{key}" in stmt, table_name
